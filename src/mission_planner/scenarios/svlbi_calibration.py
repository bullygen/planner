"""КРСДБ: каталог калибраторов и контракт тройки для L2 и L4.

Не использует контракт Single Dish. Угол — фильтр каталога, а время
перенаведения определяет SOAP. Антенная сеть этого модуля не требует.
"""


import math
from copy import deepcopy

from astropy.time import TimeDelta

from mission_planner.domain import TimeWindow, Violation
from mission_planner.errors import PlannerError
from mission_planner.physics.antenna.antenna import visibility
from mission_planner.scenarios.svlbi_ground import station_available, supports_band, validate_ground_array
from mission_planner.physics.astrometry.calibration import CalibrationSourceSelector
from mission_planner.physics.astrometry.calibration import calibration_time
from mission_planner.physics.astrometry.calibration import measurement_offsets
from mission_planner.physics.astrometry.calibration import validate_calibration_requirements
from mission_planner.physics.astrometry.geometry import eop_values
from mission_planner.physics.astrometry.geometry import unit_direction
from mission_planner.physics.spacecraft.orientation import attitude_for_target

QUALITY_FIELDS = ("bands", "max_separation_deg", "minimum_flux_jy", "minimum_compactness",
                  "max_fractional_variability", "max_measurement_age_days")


def receiver_contract(contract, mode=None):
    """Resolve an explicitly supplied calibrator mode without copying science defaults."""
    if contract is None or mode is None:
        return contract
    if not isinstance(contract, dict) or not isinstance(contract.get('receiver_modes', {}), dict):
        raise PlannerError('SVLBI_CALIBRATION_CONTRACT_INVALID', 'Нужны именованные режимы калибратора', mode=mode)
    variant = contract.get('receiver_modes', {}).get(mode)
    if variant is None:
        return None
    required = {'bands', 'recording_streams', 'additional_power_w', 'provenance'}
    allowed = required | {'duration_s', 'windows_s', 'roll_rad', 'pointing_tolerance_rad'}
    if (not isinstance(variant, dict) or not required <= set(variant) or set(variant) - allowed or
            not isinstance(variant['provenance'], dict) or not variant['provenance']):
        raise PlannerError('SVLBI_CALIBRATION_CONTRACT_INVALID', 'Нужны физические поля режима калибратора', mode=mode)
    return {key: value for key, value in contract.items() if key != 'receiver_modes'} | deepcopy(variant)


def catalogue(scenario):
    """Читать сохранённую версию; сетевых запросов внутри планирования нет."""
    raw = scenario.config.get("svlbi_calibration", {}).get("catalogue")
    from mission_planner.scenarios.data_products import require_product, CALIBRATION
    from mission_planner.scenarios.astrometry.calibration_updates import validate_catalogue_frequencies
    result = require_product(raw, CALIBRATION)
    validate_catalogue_frequencies(result, scenario.config.get('receiver_bands'))
    return result


def resolved_sources(scenario):
    """Общие для L2/L4 координаты; физический snapshot сценария не изменяется."""
    sources = {s["source_id"]: s for s in scenario.config["sources"]}
    if scenario.scenario == "svlbi" and scenario.config.get("svlbi_calibration"):
        for source in catalogue(scenario).data["sources"]:
            previous = sources.get(source["source_id"])
            if previous and any(previous.get(k) != source[k] for k in ("frame", "ra_rad", "dec_rad")):
                raise PlannerError("CALIBRATION_SOURCE_CONFLICT", "Координаты калибратора расходятся с каталогом сценария")
            sources[source["source_id"]] = source
    return sources


def calibration_request(goal, scenario):
    """Все пороги и участвующие станции задаются явно, без порогов по умолчанию."""
    request = goal.parameters.get("calibration_request", {})
    try:
        stations = request["required_station_ids"]
        known = {s["station_id"] for s in scenario.config["stations"]}
        if (request["role"] not in {"flux", "phase", "bandpass", "instrumental"}
                or not isinstance(stations, list) or not stations
                or any(not isinstance(s, str) or not s for s in stations)
                or len(set(stations)) != len(stations) or set(stations) - known
                or set(request["bands"]) != set(goal.parameters["bands"])
                or "source_id" in request and not isinstance(request["source_id"], str)):
            raise ValueError("role/stations/bands")
        for station in scenario.config["stations"]:
            if station["station_id"] in stations:
                for band in request["bands"]:
                    sefd = station["sefd_jy"][band]
                    if not supports_band(station, band) or type(sefd) not in (float, int) or not 0 < sefd < math.inf:
                        raise ValueError("station band/SEFD")
        values = {k: request[k] for k in QUALITY_FIELDS}
    except (KeyError, TypeError, ValueError) as error:
        raise PlannerError("SVLBI_CALIBRATION_REQUEST_INVALID", "Задайте роль, качество, полосы и required_station_ids с SEFD во всех полосах", goal=goal.name) from error
    validate_calibration_requirements(**values)
    return request


def calibration_options(scenario, goals, original):
    """Варианты calibration/service с окнами, ограниченными возрастом измерений."""
    request = calibration_request(original, scenario)
    sources = resolved_sources(scenario)
    by_goal = {g.name: g for g in goals.get_items()}
    try:
        triplet = [by_goal[g] for g in original.parameters["calibrates_goal_ids"]]
        service = by_goal[original.parameters["service_goal_id"]]
        if len(triplet) != 3 or len({g.target_id for g in triplet}) != 1 or service.kind != "service_scan":
            raise ValueError("triplet/service")
        science = sources[triplet[0].target_id]
    except (KeyError, TypeError, ValueError) as error:
        raise PlannerError("SVLBI_CALIBRATION_LINK", "Калибровка требует тройку одного источника и service") from error
    config = scenario.config["svlbi_calibration"]
    epoch = calibration_time(scenario.epoch_utc)
    options, rejected = [], []
    for source in catalogue(scenario).data["sources"]:
        sid = source["source_id"]
        if request.get("source_id", sid) != sid or request["role"] not in source["roles"] or not source.get("enabled", True):
            rejected.append({"source_id": sid, "reasons": ["role_or_disabled_or_fixed_source"]})
            continue
        contract = receiver_contract(config.get("contracts", {}).get(sid), original.parameters.get('receiver_mode'))
        if contract is None:
            rejected.append({"source_id": sid, "reasons": ["observation_contract_missing"]})
            continue
        try:
            duration, roll, tolerance = (contract[k] for k in ("duration_s", "roll_rad", "pointing_tolerance_rad"))
            power, bands, streams = (contract[k] for k in ("additional_power_w", "bands", "recording_streams"))
            windows = contract["windows_s"]
            if (any(type(v) not in (int, float) or not math.isfinite(v) for v in (duration, roll, tolerance, power))
                    or duration <= 0 or not 0 < tolerance < math.pi or power < 0
                    or not contract["provenance"] or set(bands) != set(request["bands"])
                    or not isinstance(streams, list) or not windows
                    or any(len(w) != 2 or any(type(v) not in (int, float) or not math.isfinite(v) for v in w)
                           or not 0 <= w[0] < w[1] for w in windows)):
                raise ValueError("contract")
            quaternion = attitude_for_target(unit_direction(source["ra_rad"], source["dec_rad"]),
                scenario.config["orientation"]["telescope_axis_body"], scenario.config["orientation"]["reference_axis_body"], roll)
        except (KeyError, TypeError, ValueError) as error:
            raise PlannerError("SVLBI_CALIBRATION_CONTRACT_INVALID", "Заполните явный контракт скана калибратора", source_id=sid) from error
        original_windows = original.windows or [TimeWindow(name="horizon", start_s=0., end_s=scenario.horizon_s)]
        windows = [(max(a, w.start_s), min(b, w.end_s, scenario.horizon_s)) for a, b in windows for w in original_windows]
        for band in request["bands"]:
            measurement = source["measurements"].get(band)
            if measurement is None:
                windows = []
                break
            begin, end = measurement_offsets(measurement, request["max_measurement_age_days"], epoch)
            windows = [(max(a, begin), min(b, end)) for a, b in windows]
        windows = sorted(set((a, b) for a, b in windows if b - a >= duration))
        if not windows:
            rejected.append({"source_id": sid, "reasons": ["measurement_time_or_band_or_window"]})
            continue
        quality = CalibrationSourceSelector().select(science, [source], **{k: request[k] for k in QUALITY_FIELDS},
            epoch_utc=(epoch + TimeDelta(windows[0][0], format="sec")).utc.isot + "Z", visibility_check=lambda s: True)
        if not quality["candidates"]:
            rejected.extend(quality["rejected"])
            continue
        goal = original.clone()
        goal.target_id, goal.duration_s = sid, float(duration)
        goal.windows = [TimeWindow(name=f"calibration-{i}", start_s=a, end_s=b) for i, (a, b) in enumerate(windows)]
        # Ссылки и требования принадлежат batch; все физические поля — контракту.
        goal.parameters = {k: deepcopy(original.parameters[k]) for k in
            ("batch_id", "batch_anchor_goal_id", "service_goal_id", "calibrates_goal_ids", "calibration_request", "fixed_session_id",
             'compatibility_class', 'resource_demands', 'receiver_mode')
            if k in original.parameters}
        goal.parameters.update(bands=deepcopy(bands), recording_streams=deepcopy(streams), additional_power_w=power,
            soap={"kind": "stop"}, requires_pointing=True, produces_observations=True,
            target_quaternion_wxyz=quaternion, pointing_tolerance_rad=tolerance)
        bus = original.parameters.get('recording_bus_resource')
        if bus is not None:
            from mission_planner.scenarios.spacecraft.spacecraft_downlink import apply_recording_bus
            apply_recording_bus(goal, bus)
        from mission_planner.scenarios.spacecraft.spacecraft_roll import calibration_roll
        calibration_roll(goal, scenario, original.parameters.get('roll_offset_rad'))
        support = service.clone()
        support.target_id = sid
        support.parameters.update(target_quaternion_wxyz=deepcopy(goal.parameters['target_quaternion_wxyz']), pointing_tolerance_rad=tolerance)
        if 'roll_offset_rad' in goal.parameters:
            support.parameters['roll_offset_rad'] = goal.parameters['roll_offset_rad']
        else:
            support.parameters.pop('roll_offset_rad', None)
        options.append({"source": source, "goal": goal, "service": support, "quality": quality["candidates"][0]})
    return options, rejected


def calibration_violations(schedule, *, geometry_only=False):
    """Повторная проверка L2/L4, включая весь scan и общие станции его тройки.

Prefix без будущей calibration не объявляет её выполненной. Для fixed-session
в spacecraft эта проверка запускается с сохранённым SVLBI-контекстом в L4.
"""
    if schedule.scenario.scenario != "svlbi":
        return []
    scenario = schedule.scenario
    try:
        validate_ground_array(scenario, require_sensitivity=not geometry_only)
    except PlannerError as error:
        return [Violation(name='svlbi-ground-array', code=error.code, message=str(error))]
    by_goal = {a.goal_id: a for a in schedule.actions}
    goals = {g.name: g for g in schedule.goals.get_items()}
    errors = []
    if geometry_only:
        # Геометрический L4 не подтверждает flux/SNR/перенос gain. Состав
        # цепочки проверен sequence_violations, фактическое исполнение и общая
        # видимость станции для science/calibration — observation_geometry.
        # L2 и полный visibility L4 используют значение по умолчанию False.
        return errors
    for action in schedule.actions:
        if action.kind != "calibration_scan":
            continue
        if (scenario.sandbox and not scenario.config.get("svlbi_calibration")
                and not action.parameters.get("calibration_request")):
            continue  # Синтетический sandbox без каталожного отбора.
        try:
            goal = goals[action.goal_id]
            options, _ = calibration_options(scenario, schedule.goals, goal)
            expected = next((o for o in options if o["source"]["source_id"] == action.target_id), None)
            support = by_goal.get(goal.parameters["service_goal_id"])
            if (expected is None or support is None or action.parameters != expected["goal"].parameters
                    or support.parameters != expected["service"].parameters
                    or support.target_id != action.target_id
                    or action.duration_s != expected["goal"].duration_s
                    or not any(w.start_s <= action.start_s and action.get_end_s() <= w.end_s for w in expected["goal"].windows)):
                raise PlannerError("SVLBI_CALIBRATION_QUALITY_INVALID", "Калибратор, измерения или контракт не подходят этому скану")
            sources = resolved_sources(scenario)
            request = calibration_request(goal, scenario)
            stations = {s["station_id"]: s for s in scenario.config["stations"]}
            intervals = [action, *[by_goal[g] for g in action.parameters["calibrates_goal_ids"]]]
            for sid in request["required_station_ids"]:
                station = stations[sid]
                for scan in intervals:
                    if not station_available(station, scan.start_s, scan.get_end_s()) or not visibility(
                            sources[scan.target_id], station, scenario.epoch_utc, scan.start_s, scan.get_end_s(),
                            eop_values(scenario.config), step_s=scenario.config["geometry_step_s"], retain_samples=False)["visible"]:
                        raise PlannerError("SVLBI_CALIBRATION_VISIBILITY", "Станция недоступна для калибровки или её научной тройки", station_id=sid)
        except (KeyError, PlannerError) as error:
            errors.append(Violation(name=f"svlbi-calibration-{len(errors)}",
                code=error.code if isinstance(error, PlannerError) else "SVLBI_CALIBRATION_LINK",
                message=str(error), activity_ids=[action.name], time_range=[action.start_s, action.get_end_s()]))
    return errors
