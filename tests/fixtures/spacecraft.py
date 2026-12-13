"""Historical synthetic inputs used only for numerical regression."""

import math

import numpy as np

from planner.domain import EngineProfile, ExperimentIntent, Goals, ObservationGoal, ScenarioSnapshot, TimeWindow
from planner.errors import PlannerError
from planner.plugins.scheduler.spacecraft.goal_references import goal_reference_fields
from tests.fixtures.power_inputs import reference_solar_array


def demo_resources(horizon_s):
    """Учебные коэффициенты отдельно от неутверждённой аппаратной схемы SSD/formatter."""
    return {
        "provenance": {"kind": "synthetic_fixture", "flight_validated": False},
        "battery": {"initial_charge_ah": 60., "capacity_ah": 70., "reserve_ah": 20., "critical_ah": 10.,
                    "bus_voltage_v": 28., "charge_efficiency": .95, "discharge_efficiency": .95},
        "storage": {"capacity_bytes": [52.8e12] * 7, "initial_used_bytes": [0.] * 7,
                    "mapping": {"GP2": [0], "GP3": [1, 2], "GP4": [3, 4], "GP5": [5, 6]},
                    "mapping_status": "unconfirmed_scenario_input", "capacity_unit": "decimal_TB"},
        "formatter": {"idle_power_w": 40., "component_unit_power_w": {"SSD": 11., "FPGA": 80., "ADC": 5., "processor_power": 40.},
                      "component_counts_by_mode": {}},
        # Панели следят за Солнцем без затенения; КПД доставки 1 — учебный вход.
        "solar_array": reference_solar_array(bus_efficiency=1.),
        "base_power_w": [{"start_s": 0., "end_s": horizon_s, "value": 700.}],
        "thermal": {"initial_temperature_k": 290., "heat_capacity_j_k": 2e5, "emissivity": .8,
                    "radiator_area_m2": 5., "sink_temperature_k": 3., "external_heat_w": 100.,
                    "electrical_heat_fraction": 1., "min_temperature_k": 200., "max_temperature_k": 330.,
                    "tolerance_k": 1e-6, "max_step_s": 10.},
        "initial_propellant_kg": 100., "propellant_reserve_kg": 10., "cryocooler_available": True,
        "integration_step_s": 5.,
    }


def demo_intent(*, seed=42, exposure_s=1200., scan_count=2):
    """Рабочий SOAP sandbox; exposure<1200 — только короткая интеграционная проверка.

Цели используют одну ориентацию для начальной проверки всей цепочки. Отдельный
generate_catalogue создаёт 1000 целей миссии; этот fixture не моделирует год.
"""
    import json
    from importlib.resources import files

    from astropy.coordinates import get_body_barycentric
    from scipy.optimize import minimize

    from planner.domain import EngineProfile, ExperimentIntent, ScenarioSnapshot
    from planner.physics.astrometry.geometry import times
    from planner.physics.spacecraft.orientation import attitude_for_target
    from planner.physics.spacecraft.orientation import normalized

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
    from tests.fixtures.receiver_inputs import receiver_bands
    config = {"description": "SOAP integration sandbox; не flight acceptance и не годовая программа",
              "receiver_bands": receiver_bands(),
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


def link_geometry(action='send-a', index=0, **changes):
    return {'action_id': action, 'link_index': index, 'ground_elevation_deg': 0.,
            'mount_solutions_deg': [[0., 15.], [180., 165.]], 'direction_mount': [1., 0., 0.],
            'mechanically_visible': True, 'radio_visible': False,
            'max_direction_rate_deg_s': .25, 'minimum_mean_direction_rate_deg_s': .3,
            'direction_rate_status': 'exceeded', 'dynamic_status': 'unknown_dynamic_margin', **changes}


def observation_intent(count=1):
    scene = ScenarioSnapshot(name='tiny', scenario='spacecraft', epoch_utc='2026-01-01T00:00:00Z',
        horizon_s=10., time_quantum_s=1., profile=EngineProfile(name='unused'),
        config={'sources':[{'source_id':'source','frame':'ICRF','ra_rad':1.,'dec_rad':.2}]})
    goals = Goals(name='goals')
    for index in range(count):
        goals.add(ObservationGoal(name=f'g{index}', kind='point', target_id='source', duration_s=2., resources=['instrument'],
            windows=[TimeWindow(name='window',start_s=0.,end_s=10.)], parameters={'scientific_value':3.,'urgency':.2}))
    return ExperimentIntent(name='intent',scenario=scene,goals=goals)
