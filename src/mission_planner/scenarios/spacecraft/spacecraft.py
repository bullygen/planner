"""Каталог и регулярные/внеплановые цели одиночного космического телескопа."""

import math

import erfa
import numpy as np

from mission_planner.scenarios.goal_references import goal_reference_fields
from mission_planner.domain import Goals, ObservationGoal, TimeWindow
from mission_planner.errors import PlannerError
from mission_planner.physics.astrometry.geometry import unit_direction


def generate_catalogue(*, count=1000, seed=42, exclusion_radius_deg=10., too_fraction=.2):
    """Равномерный solid angle вне двух ecliptic caps; режимы назначаются без пересечений."""
    if isinstance(count, bool) or not isinstance(count, int) or count < 20 or not 0 < exclusion_radius_deg < 90 or not .2 <= too_fraction <= 1:
        raise PlannerError("CATALOGUE_CONFIG", "Нужно ≥20 целей, допустимый радиус caps и ToO ≥20%")
    rng = np.random.default_rng(seed)
    obliquity = float(erfa.obl06(2451545., 0.))
    north_ecliptic = np.array([0., -math.sin(obliquity), math.cos(obliquity)])
    accepted = []
    while len(accepted) < count:
        ra = rng.uniform(0, 2 * math.pi)
        dec = math.asin(rng.uniform(-1., 1.))
        vector = unit_direction(ra, dec)
        if abs(vector @ north_ecliptic) <= math.cos(math.radians(exclusion_radius_deg)):
            accepted.append((ra, dec))
    ordering = rng.permutation(count)
    limits = [int(round(.1 * count)), int(round(.05 * count)), int(round(.05 * count))]
    modes = np.full(count, "point", dtype=object)
    cursor = 0
    for mode, number in zip(("scan_bkna", "scan_spacecraft", "spectral_survey"), limits):
        modes[ordering[cursor:cursor + number]] = mode
        cursor += number
    transient = set(rng.choice(count, size=math.ceil(too_fraction * count), replace=False).tolist())
    rows = []
    for index, (ra, dec) in enumerate(accepted):
        # 4–8 h относится ко всему обзору. Для отдельной точки нужна явная
        # экспозиция в survey contract; каталог не выдумывает её по длительности блока.
        duration_range = {"scan_bkna": [3601., 7200.], "scan_spacecraft": [3601., 7200.],
                          "spectral_survey": None, "point": [1200., 3600.]}[modes[index]]
        rows.append({"source_id": f"synthetic-target-{index:04}", "ra_rad": float(ra), "dec_rad": float(dec),
                     "frame": "ICRF", "mode": modes[index], "duration_range_s": duration_range,
                     "low_priority_too": index in transient, "enabled": True,
                     "scientific_value": 1., "priority": .1 if index in transient else 1., "urgency": 0.,
                     "provenance": {"synthetic": True, "seed": seed, "distribution": "uniform_solid_angle_rejection",
                                    "exclusion_radius_deg": exclusion_radius_deg, "ecliptic": "mean_J2000"}})
    return rows


def goals_from_catalogue(catalogue, horizon_s, *, contracts, orientation, time_quantum_s=60., seed=42, optional=True,
                         source_ids=None):
    """Компилировать выбранные источники с явными контрактами прибора/ориентации.

contracts содержит запись для каждого source_id; required_exposure_s либо задан
в ней, либо воспроизводимо выбран в диапазоне режима на сетке планирования.
Survey candidates передаются в spacecraft_mission.spectral_survey_intent.
source_ids выбирает подмножество, сохраняя происхождение полного DataProduct.
"""
    from mission_planner.scenarios.spacecraft.spacecraft_mission import observation_goal

    from mission_planner.domain import DataProduct
    if isinstance(catalogue, DataProduct):
        from mission_planner.scenarios.spacecraft.spacecraft_catalogue import catalogue_rows
        catalogue = catalogue_rows(catalogue)
    if source_ids is not None:
        catalogue = list(catalogue)
        if (not isinstance(source_ids, list) or not source_ids
                or any(not isinstance(value, str) or not value for value in source_ids)
                or len(set(source_ids)) != len(source_ids)
                or not set(source_ids) <= {row['source_id'] for row in catalogue}):
            raise PlannerError('CATALOGUE_SELECTION_INVALID', 'Нужны различные ID существующих источников')
        selected = set(source_ids)
        catalogue = [row for row in catalogue if row['source_id'] in selected]
    rng = np.random.default_rng(seed)
    goals = Goals(name="spacecraft-goals")
    for source in catalogue:
        if not source.get("enabled", True):
            continue
        if source["mode"] == "spectral_survey":
            raise PlannerError("SURVEY_BLOCK_REQUIRED", "Survey candidates требуют блока и экспозиций отдельных точек")
        contract = contracts.get(source["source_id"])
        if contract is None:
            raise PlannerError("OBSERVATION_CONTRACT_MISSING", "Нет контракта выбранного источника", source_id=source["source_id"])
        duration = contract.get("required_exposure_s", source.get("required_exposure_s"))
        if duration is None:
            if not math.isfinite(time_quantum_s) or time_quantum_s <= 0:
                raise PlannerError("TIME_INVALID", "Шаг планирования положителен")
            low, high = source["duration_range_s"]
            low, high = math.ceil(low / time_quantum_s), math.floor(high / time_quantum_s)
            if low > high:
                raise PlannerError("TIME_INVALID", "Диапазон экспозиции не содержит отсчётов сетки")
            duration = float(rng.integers(low, high + 1) * time_quantum_s)
        goals.add(observation_goal(source, duration_s=duration, contract=contract, orientation=orientation,
                    windows=[TimeWindow(name="mission", start_s=0., end_s=horizon_s)],
                    time_quantum_s=time_quantum_s, optional=optional))
    return goals


def validate_mission_events(configuration, *, horizon_s=None):
    """SVLBI даты фиксированы извне; отсутствующая post-cryo orbit не заменяется текущей."""
    sessions = configuration.get("fixed_svlbi_sessions", [])
    if not isinstance(sessions, list):
        raise PlannerError('FIXED_SESSION_INVALID', 'Календарь сеансов должен быть списком')
    years, identifiers, intervals = {}, set(), []
    for session in sessions:
        if (not isinstance(session, dict) or not isinstance(session.get('session_id'), str)
                or not session['session_id'].strip() or session['session_id'] in identifiers
                or session.get('locked') is not True or type(session.get('mission_year')) is not int
                or session['mission_year'] < 1
                or any(type(session.get(key)) not in (int, float) or not math.isfinite(session[key])
                       for key in ('start_s', 'end_s'))
                or not 0 <= session['start_s'] < session['end_s']):
            raise PlannerError("FIXED_SESSION_INVALID", "Нужны разные session_id, положительный целый mission_year, конечное окно 0 ≤ start < end и locked=true")
        identifiers.add(session['session_id'])
        if horizon_s is not None and session['end_s'] > horizon_s:
            raise PlannerError('FIXED_SESSION_INVALID', 'Все согласованные сеансы должны лежать внутри миссионного горизонта')
        intervals.append((session['start_s'], session['end_s']))
        years[session['mission_year']] = years.get(session['mission_year'], 0) + 1
    ordered = sorted(intervals)
    if any(left[1] > right[0] for left, right in zip(ordered, ordered[1:])):
        raise PlannerError('FIXED_SESSION_INVALID', 'Фиксированные внешние окна КА не должны перекрываться')
    if any(not 2 <= number <= 5 for number in years.values()):
        raise PlannerError("FIXED_SESSION_INVALID", "Нужно от 2 до 5 внешних сессий на заданный год")
    from mission_planner.scenarios.spacecraft.spacecraft_post_cryo import validate_post_cryo
    validate_post_cryo(configuration)
    return {"fixed_sessions": len(sessions), "post_cryo": "disabled"}


def demo_intent(*, seed=42, exposure_s=1200., scan_count=2):
    """Рабочий SOAP sandbox; exposure<1200 — только короткая интеграционная проверка.

Цели используют одну ориентацию для начальной проверки всей цепочки. Отдельный
generate_catalogue создаёт 1000 целей миссии; этот fixture не моделирует год.
"""
    import json
    from importlib.resources import files

    from astropy.coordinates import get_body_barycentric
    from scipy.optimize import minimize

    from mission_planner.domain import EngineProfile, ExperimentIntent, ScenarioSnapshot
    from mission_planner.physics.astrometry.geometry import times
    from mission_planner.physics.spacecraft.orientation import attitude_for_target
    from mission_planner.physics.spacecraft.orientation import normalized
    from mission_planner.scenarios.svlbi import demo_resources

    if scan_count < 1 or exposure_s < 2:
        raise PlannerError("DEMO_CONFIG_INVALID", "Нужны хотя бы одна цель и экспозиция ≥2 s")
    payload = json.loads(files("soap_adapter").joinpath("examples/spectrr_short.json").read_text())
    epoch = payload["simulation"]["start_time"] + "Z"
    instant = times(epoch, 0., 0.)
    position = np.array(payload["spacecraft"]["state_vector"][:3]) * 1000.
    earth = get_body_barycentric("earth", instant)
    anti = [normalized(position)]
    for body in ("sun", "moon"):
        anti.append(-normalized((get_body_barycentric(body, instant) - earth).xyz.to_value("m") - position))
    # Найти направление с максимальным минимальным cos угла к anti-body.
    # Ограничение ||u||≤1 даёт выпуклую задачу; нормировка увеличивает все
    # положительные margins. Это выбор учебной цели, не эвристика физики slew.
    anti = np.asarray(anti)
    center = minimize(lambda x: -x[3], [*normalized(anti.sum(axis=0)), 0.], method="SLSQP",
                      constraints=[{"type": "ineq", "fun": lambda x: 1. - x[:3] @ x[:3]},
                                   {"type": "ineq", "fun": lambda x: anti @ x[:3] - x[3]}],
                      options={"ftol": 1e-12, "maxiter": 100})
    direction = normalized(center.x[:3])
    if not center.success or np.min(anti @ direction) < math.cos(math.radians(79.95)):
        raise PlannerError("DEMO_GEOMETRY_UNAVAILABLE", "Учебная эпоха не даёт общего допустимого направления")
    quaternion = attitude_for_target(direction, [1., 0., 0.], [0., 0., 1.], 0.)
    payload["spacecraft"]["quaternion"] = quaternion
    payload["simulation"]["step"] = .5
    payload["simulation"]["output_step"] = 1.
    horizon = float(scan_count * (exposure_s + 2) + 2)
    payload["simulation"]["interval"] = horizon
    from mission_planner.scenarios.spacecraft.spacecraft_post_cryo import disabled_program
    from mission_planner.physics.instrumentation.instrument_bands import default_receiver_bands
    config = {"description": "SOAP integration sandbox; не flight acceptance и не годовая программа",
              "receiver_bands": default_receiver_bands(),
              "post_cryo": disabled_program(),
              "sources": [{"source_id": "synthetic-point", "ra_rad": math.atan2(direction[1], direction[0]) % (2 * math.pi),
                           "dec_rad": math.asin(direction[2]), "frame": "ICRF", "enabled": True,
                           "provenance": {"synthetic": True}}],
              "soap_payload": payload, "soap_timeout_s": 120., "wheel_momentum_limits_nms": [6280. * .02388] * 4,
              "resources": demo_resources(horizon), "eop": {"xp_rad": 0., "yp_rad": 0., "dut1_s": 0.},
              "orientation": {"frame": "geometric_ICRF", "ephemeris": "astropy_builtin", "telescope_axis_body": [1., 0., 0.],
                              "max_anti_body_angle_deg": {"Sun": 80., "Earth": 80., "Moon": 80.},
                              "shield_face_constraints": [], "safety_buffer_deg": .05,
                              "provenance": {"synthetic": True, "shield_geometry_confirmed": False}},
              "transition": {"duration_grid_s": [10., 30., 60., 120.], "angular_rate_tolerance_rad_s": 1e-5,
                             "max_native_evaluations": 100, "routine_parameters": {"additional_power_w": 0.}},
              "gds": {"iterations": 30, "restarts": 1, "repair_steps": 20}, "constraints": [],
              "planning_metrics": {"action_kinds": ["point"]},
              "objectives": [{"name": "scheduled_time", "source": "planning", "metric": "scheduled_time_s", "direction": "max", "unit": "s"},
                             {"name": "battery_margin", "source": "telemetry", "metric": "battery_reserve_margin_ah",
                              "reduction": "min", "direction": "max", "unit": "Ah"}]}
    scenario = ScenarioSnapshot(frame="ICRF", goal_reference_fields=goal_reference_fields("spacecraft"), name="spacecraft-demo", scenario="spacecraft", epoch_utc=epoch, horizon_s=horizon,
                                time_quantum_s=1., seed=seed, config=config, sandbox=True,
                                profile=EngineProfile(name="spacecraft", twin="soap"))
    goals = Goals(name="spacecraft-demo-goals")
    for index in range(scan_count):
        start = float(2 + index * (exposure_s + 2))
        goals.add(ObservationGoal(name=f"point-{index}", target_id="synthetic-point", kind="point", duration_s=float(exposure_s),
                                  resources=["spacecraft"], windows=[TimeWindow(name="window", start_s=start, end_s=start + exposure_s)],
                                  parameters={"soap": {"kind": "stop"}, "target_quaternion_wxyz": quaternion,
                                              "pointing_tolerance_rad": 1e-4, "produces_observations": True,
                                              "scientific_value": 1., "urgency": 0.,
                                              "partial_science_allowed": False}))
    return ExperimentIntent(name="spacecraft-demo", scenario=scenario, goals=goals, seed=seed)
