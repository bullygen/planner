"""Spacecraft: общий контракт калибровок для L2 и проверки данных L4.

Антеннам модуль не нужен. Периодические КРСДБ калибровки имеют отдельный
контракт scan_batch и не превращаются здесь в калибровки Single Dish.
Кандидаты проверяются полным GDS/L3; угловое расстояние не оценивает slew.
"""


import math
from copy import deepcopy

from astropy.time import TimeDelta

from planner.domain import TimeWindow, Violation
from planner.errors import PlannerError
from planner.physics.astrometry.calibration import CalibrationSourceSelector
from planner.physics.astrometry.calibration import calibration_time
from planner.physics.astrometry.calibration import measurement_offsets
from planner.physics.astrometry.calibration import validate_calibration_requirements
from planner.plugins.scheduler.spacecraft.spacecraft_mission import observation_goal

QUALITY_FIELDS = ("bands", "max_separation_deg", "minimum_flux_jy", "minimum_compactness",
                  "max_fractional_variability", "max_measurement_age_days")


def calibration_request(goal):
    """Научные пороги и допустимый разрыв задаются пользователем, без скрытых defaults."""
    request = goal.parameters.get("calibration_request", {})
    try:
        if (request["role"] not in {"flux", "phase", "bandpass", "instrumental"}
                or request["position"] not in {"before", "after"}
                or any(isinstance(request[k], bool) or not math.isfinite(request[k])
                       for k in ("min_gap_s", "max_gap_s"))
                or not 0 <= request["min_gap_s"] <= request["max_gap_s"]):
            raise ValueError("role/gap")
        for key in QUALITY_FIELDS:
            request[key]
    except (KeyError, ValueError, TypeError) as error:
        raise PlannerError("CALIBRATION_REQUEST_INVALID", "Задайте роль, качество, положение и min/max разрыв калибровки", goal=goal.name) from error
    validate_calibration_requirements(**{key: request[key] for key in QUALITY_FIELDS})
    return request


def _catalogue(scenario):
    raw = scenario.config.get("calibration", {}).get("catalogue")
    from planner.plugins.science.data_products import require_product, CALIBRATION
    from planner.plugins.science.astrometry.calibration_updates import validate_catalogue_frequencies
    result = require_product(raw, CALIBRATION)
    validate_catalogue_frequencies(result, scenario.config.get('receiver_bands'))
    return result


def calibration_sources(scenario):
    """Канонические координаты калибраторов без изменения физического snapshot."""
    return _catalogue(scenario).data["sources"] if scenario.scenario == "spacecraft" and scenario.config.get("calibration") else []


def calibration_constraints(goals):
    """Производные L2 precedence, без записи новых ограничений в физический config."""
    rules = []
    for goal in goals.get_items():
        cal_id = goal.parameters.get("calibration_goal_id")
        if not goal.parameters.get("flag_is_calibration_needed") or not cal_id:
            continue
        request = calibration_request(goal)
        before, after = (goal.name, cal_id) if request["position"] == "after" else (cal_id, goal.name)
        rules.append({"name": f"calibration-link-{goal.name}", "kind": "hard", "approval_state": "released",
                      "expression": {"kind": "precedence", "before": before, "after": after,
                                     "min_gap_s": request["min_gap_s"], "max_gap_s": request["max_gap_s"]}})
    return rules


def calibration_options(scenario, science_goal):
    """Качество каталога и точные окна возраста измерений; видимость проверяет L3."""
    request = calibration_request(science_goal)
    catalogue = _catalogue(scenario)
    source = next((s for s in scenario.config["sources"] if s["source_id"] == science_goal.target_id), None)
    if source is None:
        raise PlannerError("SOURCE_UNAVAILABLE", "Нет научного источника в каталоге")
    epoch = calibration_time(scenario.epoch_utc)
    contracts = scenario.config["calibration"].get("contracts", {})
    options, rejected = [], []
    for calibrator in catalogue.data["sources"]:
        sid = calibrator["source_id"]
        if request.get("source_id") is not None and request["source_id"] != sid:
            rejected.append({"source_id": sid, "reasons": ["different_requested_source"]})
            continue
        if request["role"] not in calibrator["roles"] or not calibrator.get("enabled", True):
            rejected.append({"source_id": sid, "reasons": ["role_or_disabled"]})
            continue
        if sid not in contracts:
            rejected.append({"source_id": sid, "reasons": ["observation_contract_missing"]})
            continue
        contract = contracts[sid]
        if not set(request["bands"]) <= set(contract.get("instrument", {}).get("bands", [])):
            rejected.append({"source_id": sid, "reasons": ["instrument_band_coverage"]})
            continue
        try:
            windows = [(float(a), float(b)) for a, b in contract.get("windows_s", [[0., scenario.horizon_s]])]
            duration = contract["required_exposure_s"]
            if (not windows or not math.isfinite(duration) or duration <= 0
                    or any(not 0 <= a < b < math.inf for a, b in windows)):
                raise ValueError("windows/duration")
        except (KeyError, TypeError, ValueError) as error:
            raise PlannerError("CALIBRATION_CONTRACT_INVALID", "Проверьте длительность и границы интервалов калибратора", source_id=sid) from error
        windows = [(a, min(b, scenario.horizon_s)) for a, b in windows if min(b, scenario.horizon_s) - a >= duration]
        # Требуем измерения, пригодные на всём интервале калибровки, включая конец.
        for band in request["bands"]:
            measurement = calibrator["measurements"].get(band)
            if not measurement:
                windows = []
                break
            begin, end = measurement_offsets(measurement, request["max_measurement_age_days"], epoch)
            windows = [(max(a, begin), min(b, end)) for a, b in windows if min(b, end) - max(a, begin) >= duration]
        if not windows:
            rejected.append({"source_id": sid, "reasons": ["measurement_time_or_band"]})
            continue
        quality = CalibrationSourceSelector().select(source, [calibrator],
            **{k: request[k] for k in QUALITY_FIELDS},
            epoch_utc=(epoch + TimeDelta(windows[0][0], format="sec")).utc.isot + "Z",
            visibility_check=lambda s: s.get("enabled", True))
        if not quality["candidates"]:
            rejected.extend(quality["rejected"])
            continue
        # Calibration не получает научной ценности основной цели.
        target = dict(calibrator, mode="calibration", scientific_value=0., urgency=0.)
        free_horizon = 'windows_s' not in contract and windows == [(0., scenario.horizon_s)]
        allowed = [] if free_horizon else [
            TimeWindow(name=f"calibration-{i}", start_s=a, end_s=b) for i, (a, b) in enumerate(windows)]
        goal = observation_goal(target, duration_s=duration, windows=allowed,
            contract=contract, orientation=scenario.config["orientation"], time_quantum_s=scenario.time_quantum_s)
        goal.name = f"calibration-for-{science_goal.name}"
        goal.parameters.update(calibrates_goal_id=science_goal.name, calibration_role=request["role"])
        from planner.plugins.scheduler.spacecraft.spacecraft_roll import calibration_roll
        calibration_roll(goal, scenario, science_goal.parameters.get('calibration_roll_offset_rad'))
        options.append({"source": deepcopy(calibrator), "goal": goal, "quality": quality["candidates"][0]})
    return options, rejected


def calibration_violations(schedule, *, allow_pending=False):
    """Связь, порядок, разрыв, контракт и качество проверяются после ручной правки.

    allow_pending используется только внутренним физическим prefix probe L2:
    будущая калибровка ещё может отсутствовать, но её ID уже обязан быть задан.
    Полный check и L4 всегда требуют завершённой цепочки.
    """
    if schedule.scenario.scenario != "spacecraft":
        return []
    errors = []
    by_goal = {a.goal_id: a for a in schedule.actions}
    for goal in schedule.goals.get_items():
        if not goal.parameters.get("flag_is_calibration_needed") or goal.name not in by_goal:
            continue
        action = by_goal[goal.name]
        calibration = by_goal.get(goal.parameters.get("calibration_goal_id"))
        code, message = None, None
        try:
            request = calibration_request(goal)
            if not goal.parameters.get("calibration_goal_id"):
                raise PlannerError("CALIBRATION_REQUIRED", "Наблюдение требует назначения калибратора")
            if calibration is None:
                if allow_pending:
                    continue
                raise PlannerError("CALIBRATION_MISSING", "Калибровочное действие отсутствует")
            options, _ = calibration_options(schedule.scenario, goal)
            expected = next((o["goal"] for o in options if o["source"]["source_id"] == calibration.target_id), None)
            if (expected is None or calibration.kind != "calibration" or calibration.duration_s < expected.duration_s
                    or calibration.parameters != expected.parameters or set(calibration.resources) != set(expected.resources)
                    or expected.windows and not any(w.start_s <= calibration.start_s and calibration.get_end_s() <= w.end_s for w in expected.windows)):
                raise PlannerError("CALIBRATION_QUALITY_INVALID", "Калибровка не соответствует каталогу, сроку измерений или контракту прибора")
            before, after = (action, calibration) if request["position"] == "after" else (calibration, action)
            gap = after.start_s - before.get_end_s()
            if not request["min_gap_s"] - 1e-8 <= gap <= request["max_gap_s"] + 1e-8:
                raise PlannerError("CALIBRATION_GAP", "Калибровка нарушает заданный порядок или допустимый разрыв")
        except PlannerError as error:
            code, message = error.code, error.message
        if code:
            errors.append(Violation(name=f"calibration-{len(errors)}", code=code, message=message,
                activity_ids=[action.name, *([calibration.name] if calibration else [])],
                time_range=[action.start_s, action.get_end_s()]))
    return errors
