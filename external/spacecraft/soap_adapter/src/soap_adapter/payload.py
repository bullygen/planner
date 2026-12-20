"""SOAP JSON loading, validation, path normalization and action helpers."""

from __future__ import annotations

import json
import math
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from soap_adapter.contracts import SimulationIssue

from soap_adapter.actions import SoapAction
from soap_adapter.issues import make_issue
from soap_adapter.errors import SoapAdapterError

DEFAULT_INPUT_FILES = {
    "egm_path": "EGM2008.dat",
    "eop_path": "eop.txt",
    "tls_path": "naif0012.tls",
    "eph_path": "de440.bsp",
    "gm_path": "gm_de440.tpc",
    "igrf_path": "2015_2020_2025_igrf.dat",
}

# L3 spacecraft/svlbi: имена входов SOAP, разрешённых серверной конфигурации.
# Установку/проверку самих файлов выполняет адаптер; HTTP знает только этот контракт.
CONFIGURATION_FILES = (*DEFAULT_INPUT_FILES.values(), 'EGM2008_new.dat', 'EGM96.dat',
                       'final_orbit370.txt', 'ТЭ6_polygons.vtk')
CONFIGURATION_FILE_KEYS = ('vtk_coeffs',)

MODE_NAMES = {
    "stop": "stop_motion",
    "scan": "scan_motion",
    "slew": "slew_motion",
    "dump": "dump",
}


def load_payload(source: Mapping[str, Any] | str | Path) -> tuple[dict[str, Any], Path]:
    """Load a payload and return it with the directory for relative inputs."""

    if isinstance(source, Mapping):
        return deepcopy(dict(source)), Path.cwd()
    path = Path(source).expanduser().resolve()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise SoapAdapterError("2228_SOAP_CONFIG_READ", f"Cannot read {path}: {exc}") from exc
    except UnicodeError as exc:
        raise SoapAdapterError("2227_SOAP_CONFIG_JSON", f"Invalid UTF-8 in {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise SoapAdapterError("2227_SOAP_CONFIG_JSON",
            f"SOAP configuration is not valid JSON at line {exc.lineno}, "
            f"column {exc.colno}: {exc.msg}"
        ) from exc
    if not isinstance(data, dict):
        raise SoapAdapterError("2229_SOAP_CONFIG_ROOT", "SOAP JSON root must be an object")
    return data, path.parent


def _number(value: Any, field: str, *, positive: bool = False, nonnegative: bool = False) -> float:
    if isinstance(value, bool):
        raise SoapAdapterError("0642_LOCAL_NUMBER", f"{field} must be a number")
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError) as error:
        raise SoapAdapterError("0642_LOCAL_NUMBER", f"{field} must be a number") from error
    if not math.isfinite(result):
        raise SoapAdapterError("0642_LOCAL_NUMBER", f"{field} must be finite")
    if positive and result <= 0:
        raise SoapAdapterError("0642_LOCAL_NUMBER", f"{field} must be positive")
    if nonnegative and result < 0:
        raise SoapAdapterError("0642_LOCAL_NUMBER", f"{field} must be non-negative")
    return result


def _vector(value: Any, length: int, field: str) -> tuple[float, ...]:
    if not isinstance(value, (list, tuple)) or len(value) != length:
        raise SoapAdapterError("0642_LOCAL_NUMBER", f"{field} must contain {length} values")
    return tuple(_number(item, field) for item in value)


def parse_time(value: Any, field: str) -> datetime:
    if not isinstance(value, str):
        raise SoapAdapterError("2267_SOAP_TIME_INVALID", f"{field} must be an ISO timestamp string")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise SoapAdapterError("2267_SOAP_TIME_INVALID", f"{field} is not a valid ISO timestamp") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


@lru_cache(maxsize=256)
def _uniform_utc_interval(start: datetime, duration_s: float) -> bool:
    """SOAP datetime axis допустима только без добавочной секунды внутри run.

Сравнение с SI-интервалом Astropy не исправляет часы native симулятора:
неподдерживаемый интервал отвергается до ensure_ready и запуска процесса.
Допуск 2 μs покрывает точность datetime, как в адаптере OEM.
"""
    from astropy.time import Time, TimeDelta
    begin = Time(start, scale="utc")
    end = begin + TimeDelta(duration_s, format="sec")
    try:
        civil_duration = (end.to_datetime(timezone=timezone.utc) - start).total_seconds()
    except ValueError:
        return False
    return abs(civil_duration - duration_s) <= 2e-6


def _issue(code: str, message: str, description: str | None = None) -> SimulationIssue:
    return make_issue(code, message, description or message)


def _component_issue(component, index, error, default):
    code = getattr(error, "code", default)
    detail = getattr(error, "message", str(error))
    return _issue(default if code == "0642_LOCAL_NUMBER" else code, f"{component}[{index}]: {detail}")


def _validate_finite_tree(
    value: Any,
    issues: list[SimulationIssue],
    path: str = "payload",
) -> None:
    if isinstance(value, bool) or value is None or isinstance(value, str):
        return
    if isinstance(value, (int, float)):
        try:
            finite = math.isfinite(float(value))
        except (OverflowError, TypeError, ValueError):
            finite = False
        if not finite:
            issues.append(_issue("0642_LOCAL_NUMBER", f"{path} must be finite"))
        return
    if isinstance(value, Mapping):
        for key, child in value.items():
            _validate_finite_tree(child, issues, f"{path}.{key}")
        return
    if isinstance(value, (list, tuple)):
        for index, child in enumerate(value):
            _validate_finite_tree(child, issues, f"{path}[{index}]")


def _validate_group_count(
    issues: list[SimulationIssue],
    parent: Mapping[str, Any],
    name: str,
    code_prefix: str,
    *,
    expected_parameters: int | None = None,
) -> tuple[int, Sequence[Any]] | None:
    group = parent.get(name)
    if group is None:
        return None
    if not isinstance(group, Mapping):
        issues.append(_issue(f"{code_prefix}1_{name}.parameters", f"{name} must be an object"))
        return None
    raw_count = group.get("count")
    if not isinstance(raw_count, int) or isinstance(raw_count, bool):
        issues.append(_issue(f"{code_prefix}0_{name}.count", f"{name}.count is required"))
        return None
    if raw_count < 0:
        issues.append(_issue(f"{code_prefix}1_{name}.count", f"{name}.count must be non-negative"))
        return None
    count = raw_count
    parameters = group.get("parameters")
    expected = count if expected_parameters is None else expected_parameters
    if not isinstance(parameters, list) or len(parameters) != expected:
        issues.append(
            _issue(
                f"{code_prefix}1_{name}.parameters",
                f"{name}.count does not match parameters length",
            )
        )
        return None
    return count, parameters


def _validate_attitude_modes(
    payload: Mapping[str, Any], issues: list[SimulationIssue],
    simulation_start: datetime | None, duration_s: float | None,
) -> None:
    modes = payload.get("attitude_modes", {})
    if not isinstance(modes, Mapping):
        issues.append(_issue("0635_LOCAL_ATTITUDE_MODES", "attitude_modes must be an object"))
        return
    code_by_mode = {
        "dump": "161",
        "scan_motion": "162",
        "slew_motion": "163",
        "stop_motion": "164",
    }
    simulation_stop = None
    if simulation_start is not None and duration_s is not None:
        simulation_stop = simulation_start + timedelta(seconds=duration_s)
    intervals: list[tuple[datetime, datetime, str, int]] = []
    for mode, group in modes.items():
        if mode not in code_by_mode:
            continue
        code = code_by_mode[mode]
        result = _validate_group_count(issues, modes, mode, code)
        if result is None:
            continue
        _, parameters = result
        for index, item in enumerate(parameters):
            if not isinstance(item, Mapping):
                issues.append(_issue(f"{code}1_{mode}.parameters", f"{mode}[{index}] must be an object"))
                continue
            try:
                field = "start_time"
                start = parse_time(item.get("start_time"), f"{mode}[{index}].start_time")
                field = "stop_time"
                stop = parse_time(item.get("stop_time"), f"{mode}[{index}].stop_time")
                if stop <= start:
                    raise ValueError(f"{mode}[{index}] stop_time must be after start_time")
                if mode == "scan_motion":
                    field = "velocity"
                    _vector(item.get("velocity"), 3, f"{mode}[{index}].velocity")
                if mode == "slew_motion":
                    field = "quaternion"
                    quaternion = _vector(item.get("quaternion"), 4, f"{mode}[{index}].quaternion")
                    norm = math.sqrt(sum(value * value for value in quaternion))
                    if abs(norm - 1.0) > 1e-6:
                        raise ValueError(f"{mode}[{index}].quaternion must have unit norm")
            except (TypeError, ValueError) as exc:
                suffix = "" if field not in item and field in ("start_time", "stop_time") else "." + field
                issues.append(_issue(f"{code}{int(field in item)}_{mode}[{index}]{suffix}", str(exc)))
                continue
            if (
                simulation_start is not None
                and simulation_stop is not None
                and (start < simulation_start or stop > simulation_stop)
            ):
                issues.append(
                    _issue(
                        "0633_LOCAL_ACTION_BOUNDS",
                        f"{mode}[{index}] lies outside the simulation interval",
                    )
                )
            intervals.append((start, stop, mode, index))

    intervals.sort()
    for left_index, left in enumerate(intervals):
        for index in range(left_index + 1, len(intervals)):
            right = intervals[index]
            if right[0] > left[1]:
                break
            overlap = right[0] < left[1] and left[0] < right[1]
            touching_stop_scan = (
                right[0] == left[1]
                and {left[2], right[2]} == {"stop_motion", "scan_motion"}
            )
            touching_scans = right[0] == left[1] and left[2] == right[2] == "scan_motion"
            if overlap or touching_stop_scan or touching_scans:
                issues.append(
                    _issue(
                        "24",
                        f"SOAP attitude intervals conflict: {left[2]}[{left[3]}] and {right[2]}[{right[3]}]",
                        "Режимы ориентации пересекаются или используют запрещённое соприкосновение границ.",
                    )
                )


def validate_payload(payload: Mapping[str, Any]) -> tuple[SimulationIssue, ...]:
    """Fast validation mirroring the documented SOAP JSON contract."""

    issues: list[SimulationIssue] = []
    _validate_finite_tree(payload, issues)
    simulation = payload.get("simulation")
    spacecraft = payload.get("spacecraft")
    start = duration = None
    if not isinstance(simulation, Mapping):
        issues.append(_issue("0643_LOCAL_SIMULATION", "simulation block is required"))
    else:
        if simulation.get("orbit_file") is not None and (not isinstance(simulation["orbit_file"], str) or not simulation["orbit_file"].strip()):
            issues.append(_issue("1121_orbit_file", "simulation.orbit_file must be a nonempty filename"))
        for field, code in (("interval", "1110_interval"), ("step", "1150_step"), ("start_time", "1140_start_time")):
            if field not in simulation:
                issues.append(_issue(code, f"simulation.{field} is required"))
        for field, code in (("interval", "1111_interval"), ("step", "1151_step"), ("output_step", "1131_output_step")):
            if field not in simulation:
                continue
            try:
                if field == "interval":
                    duration = _number(simulation[field], "simulation.interval", nonnegative=True)
                else:
                    _number(simulation[field], f"simulation.{field}", positive=True)
            except (TypeError, ValueError) as exc:
                issues.append(_issue(code, str(exc)))
        if "start_time" in simulation:
            try:
                start = parse_time(simulation["start_time"], "simulation.start_time")
            except ValueError as exc:
                issues.append(_issue("1141_start_time", str(exc)))
        if start is not None and duration is not None and not _uniform_utc_interval(start, duration):
            issues.append(_issue("0645_LOCAL_TIME_SCALE_UNSUPPORTED",
                "Интервал SOAP пересекает добавочную секунду UTC",
                "Текущие payload/output часы SOAP не поддерживают leap second; run не запускается."))

    if not isinstance(spacecraft, Mapping):
        issues.append(_issue("0644_LOCAL_SPACECRAFT", "spacecraft block is required"))
    else:
        checks = (
            ("state_vector", 6, "1250_state_vector", "1251_state_vector"),
            ("quaternion", 4, "1240_quaternion", "1241_quaternion"),
            ("angular_velocity", 3, None, "1211_angular_velocity"),
            ("inertia_tensor", 3, "1220_inertia_tensor", "1221_inertia_tensor"),
        )
        for field, length, missing_code, invalid_code in checks:
            if field not in spacecraft:
                if missing_code:
                    issues.append(_issue(missing_code, f"spacecraft.{field} is required"))
                continue
            try:
                values = _vector(spacecraft[field], length, f"spacecraft.{field}")
                if field == "quaternion":
                    norm = math.sqrt(sum(value * value for value in values))
                    if abs(norm - 1.0) > 1e-6:
                        raise ValueError("spacecraft.quaternion must have unit norm in w,x,y,z order")
            except (TypeError, ValueError) as exc:
                issues.append(_issue(invalid_code, str(exc)))
        if "mass" not in spacecraft:
            issues.append(_issue("1230_mass", "spacecraft.mass is required"))
        else:
            try:
                _number(spacecraft["mass"], "spacecraft.mass", positive=True)
            except (TypeError, ValueError) as exc:
                issues.append(_issue("1231_mass", str(exc)))

    geometry = payload.get("geometry", {})
    if not isinstance(geometry, Mapping):
        issues.append(_issue("0640_LOCAL_GEOMETRY", "geometry must be an object"))
    else:
        _validate_group_count(issues, geometry, "polygons", "132")
        _validate_group_count(issues, geometry, "solar_panels", "133")

    controls = payload.get("control_systems", {})
    if not isinstance(controls, Mapping):
        issues.append(_issue("0636_LOCAL_CONTROLS", "control_systems must be an object"))
    else:
        if "gyrostats" in controls and "reaction_wheels" in controls:
            issues.append(_issue("0637_LOCAL_CONTROL_CONFLICT", "gyrostats and reaction_wheels are mutually exclusive"))
        if "reaction_wheels" in controls and isinstance(controls["reaction_wheels"], Mapping):
            raw_count = controls["reaction_wheels"].get("count", -1)
            count = raw_count if isinstance(raw_count, int) and not isinstance(raw_count, bool) else -1
            if count <= 0 or count % 4:
                issues.append(_issue("1461_reaction_wheels.count", "reaction_wheels.count must be a positive multiple of four"))
            else:
                wheel_group = _validate_group_count(issues, controls, "reaction_wheels", "146", expected_parameters=count // 4)
                for index, wheel in enumerate(wheel_group[1] if wheel_group else []):
                    try:
                        moments = _vector(wheel["inertia"], 3, "reaction wheel principal inertia, kg m^2")
                        if min(moments) <= 0 or 2 * max(moments) > sum(moments) + 1e-12:
                            raise SoapAdapterError("1630_WHEEL_INERTIA_INVALID", "Principal inertia must be positive and satisfy triangle inequalities")
                        if not math.isclose(moments[0], moments[1], abs_tol=1e-12, rel_tol=0):
                            raise SoapAdapterError("2270_SOAP_WHEEL_SYMMETRY", "SOAP wheel model requires an axisymmetric rotor (Ix=Iy)")
                        # Training §13: характеристики привода задаёт аппаратный
                        # JSON. Не заменяем пропуск числом из учебного примера.
                        # Нуль acc_speed в native означает подстановку dump_speed,
                        # поэтому обе скорости изменения момента нужны явно.
                        for field in ("dump_speed", "acc_speed"):
                            value = wheel[field]
                            if type(value) not in (int, float):
                                raise SoapAdapterError("0642_LOCAL_NUMBER", f"{field} must be an explicit JSON number")
                            _number(value, field, positive=True)
                    except (KeyError, TypeError, ValueError) as error:
                        issues.append(_component_issue("reaction_wheels", index, error, "1461_reaction_wheels.parameters"))
        if "gyrostats" in controls and isinstance(controls["gyrostats"], Mapping):
            raw_count = controls["gyrostats"].get("count", -1)
            count = raw_count if isinstance(raw_count, int) and not isinstance(raw_count, bool) else -1
            if count <= 0 or count % 3:
                issues.append(_issue("1431_gyrostats.count", "gyrostats.count must be a positive multiple of three"))
            else:
                _validate_group_count(issues, controls, "gyrostats", "143")
        for name, prefix in (("magnetorquers", "144"), ("pulse_engines", "145"), ("correction_engines", "142")):
            _validate_group_count(issues, controls, name, prefix)
        engines = controls.get("pulse_engines")
        if isinstance(engines, Mapping) and isinstance(engines.get("parameters"), list):
            for index, engine in enumerate(engines["parameters"]):
                try:
                    if not isinstance(engine, Mapping) or "limits" in engine or "mass" in engine:
                        raise ValueError("Use explicit exhaust velocity, propellant mass and thrust limit")
                    _vector(engine["position"], 3, "pulse engine position, m")
                    velocity = _vector(engine["effective_exhaust_velocity_body_m_s"], 3, "effective exhaust velocity, m/s")
                    if not any(velocity):
                        raise SoapAdapterError("2233_SOAP_EXHAUST_VELOCITY", "Effective exhaust velocity cannot be zero")
                    _number(engine["propellant_mass_kg"], "propellant_mass_kg", nonnegative=True)
                    _number(engine["max_thrust_n"], "max_thrust_n", positive=True)
                except (KeyError, TypeError, ValueError) as error:
                    issues.append(_component_issue("pulse_engines", index, error, "2266_SOAP_THRUSTER_PARAMETERS"))
        order = controls.get("control_order")
        if order is not None:
            allowed = ("0", "r", "g", "m")
            for key, default in (("first", None), ("second", "0")):
                if not isinstance(order, Mapping) or order.get(key, default) not in allowed:
                    issues.append(_issue(f"1411_control_order.{key}", f"control_order.{key} must be one of 0, r, g, m"))
                    if not isinstance(order, Mapping):
                        break

    forces = payload.get("forces", {})
    if not isinstance(forces, Mapping):
        issues.append(_issue("0639_LOCAL_FORCES", "forces must be an object"))
    else:
        codes = {
            "gravity_force": "1711_gravity_force",
            "gravity_torque": "1731_gravity_torque",
            "magnetic_torque": "1741_magnetic_torque",
            "outer_gravity": "1751_outer_gravity",
            "solar_pressure_force": "1761_solar_pressure_force",
            "solar_pressure_torque": "1771_solar_pressure_torque",
        }
        for field, code in codes.items():
            if field in forces and not isinstance(forces[field], bool):
                issues.append(_issue(code, f"forces.{field} must be boolean"))

    _validate_attitude_modes(payload, issues, start, duration)
    filenames = payload.get("filenames", {})
    if not isinstance(filenames, Mapping):
        issues.append(_issue("0638_LOCAL_FILENAMES", "filenames must be an object"))
    unique: dict[tuple[str, str], SimulationIssue] = {}
    for issue in issues:
        unique[(issue.code, issue.message)] = issue
    return tuple(unique.values())


def _format_time(start: datetime, offset_s: float) -> str:
    value = start + timedelta(seconds=offset_s)
    return value.astimezone(timezone.utc).replace(tzinfo=None).isoformat(timespec="milliseconds")


def compile_actions(
    payload: Mapping[str, Any], actions: Iterable[SoapAction]
) -> dict[str, Any]:
    """Return a payload containing exactly the supplied safe action sequence."""

    result = dict(payload)
    if not isinstance(result.get("simulation"), Mapping):
        raise SoapAdapterError("0643_LOCAL_SIMULATION", "simulation block is required")
    result["simulation"] = simulation = dict(result["simulation"])
    start = parse_time(simulation.get("start_time"), "simulation.start_time")
    commands = tuple(actions)
    if not all(isinstance(action, SoapAction) for action in commands):
        raise SoapAdapterError("0634_LOCAL_ACTION_INVALID", "Expected SoapAction values")
    ordered = sorted(commands, key=lambda action: (action.start_s, action.end_s, action.kind))
    groups: dict[str, list[dict[str, Any]]] = {}
    for action in ordered:
        item: dict[str, Any] = {
            "start_time": _format_time(start, action.start_s),
            "stop_time": _format_time(start, action.end_s),
        }
        if action.kind == "scan":
            item["velocity"] = list(action.parameters["velocity"])
        elif action.kind == "slew":
            item["quaternion"] = list(action.parameters["quaternion"])
        groups.setdefault(MODE_NAMES[action.kind], []).append(item)
    result["attitude_modes"] = {
        name: {"count": len(parameters), "parameters": parameters}
        for name, parameters in groups.items()
    }
    if ordered:
        simulation["interval"] = max(
            _number(simulation.get("interval", 0.0), "simulation.interval", nonnegative=True),
            max(action.end_s for action in ordered),
        )
    return result


def with_actions(payload: Mapping[str, Any], actions: Iterable[SoapAction]) -> dict[str, Any]:
    """Build and validate an independent payload for use outside a simulator run."""
    result = compile_actions(deepcopy(payload), actions)
    issues = validate_payload(result)
    errors = [issue for issue in issues if issue.severity == "error"]
    if errors:
        summary = "; ".join(f"{issue.code}: {issue.message}" for issue in errors)
        raise SoapAdapterError("0634_LOCAL_ACTION_INVALID", summary)
    return result


def prepare_payload(
    payload: Mapping[str, Any],
    *,
    source_dir: Path,
    run_dir: Path,
    files_dir: Path,
    validation_only: bool = False,
) -> tuple[dict[str, Any], tuple[SimulationIssue, ...]]:
    """Resolve local assets and force all outputs into one run directory."""

    result = deepcopy(dict(payload))
    warnings: list[SimulationIssue] = []
    # Входной допуск нормы описывает ту же ориентацию. Перед native расчётом
    # передаём единичное представление: иначе acos относительного кватерниона
    # может получить значение больше единицы даже для малого поворота.
    def unit_quaternion(values):
        try:
            numbers = _vector(values, 4, 'quaternion')
            norm = math.hypot(*numbers)
        except (TypeError, ValueError, OverflowError):
            return values
        if abs(norm - 1.) > 1e-6:
            return values  # Неверный ввод сохраняется для обычной проверки.
        return [value / norm for value in numbers]

    body = result.get('spacecraft', {})
    if isinstance(body, dict) and 'quaternion' in body:
        body['quaternion'] = unit_quaternion(body['quaternion'])
    modes = result.get('attitude_modes')
    slew = modes.get('slew_motion') if isinstance(modes, dict) else None
    commands = slew.get('parameters') if isinstance(slew, dict) else None
    for command in commands if isinstance(commands, (list, tuple)) else ():
        if isinstance(command, dict) and 'quaternion' in command:
            command['quaternion'] = unit_quaternion(command['quaternion'])
    simulation = result.setdefault("simulation", {})
    input_statistics = simulation.get("input_statistics")
    if input_statistics is True or input_statistics in ("true", "True", 1):
        simulation["input_statistics"] = False
        warnings.append(
            make_issue(
                "0525_INTERACTIVE_INPUT_STATISTICS_DISABLED",
                "simulation.input_statistics was disabled",
                "Интерактивный запрос Y/N отключён; проверка возвращается через Python API.",
                severity="warning",
            )
        )
    if validation_only:
        simulation["interval"] = 0.0

    if simulation.get("orbit_file"):
        # Orbit lives in simulation, unlike SPICE/EGM inputs in filenames.
        # Never silently fall back to an unrelated asset with the same basename.
        orbit = Path(simulation["orbit_file"]).expanduser()
        simulation["orbit_file"] = str((orbit if orbit.is_absolute() else source_dir / orbit).resolve())

    filenames = result.setdefault("filenames", {})
    inputs = filenames.setdefault("input", {})
    for field, default_name in DEFAULT_INPUT_FILES.items():
        raw = inputs.get(field)
        if raw:
            candidate = Path(str(raw)).expanduser()
            if not candidate.is_absolute():
                candidate = (source_dir / candidate).resolve()
            if not candidate.is_file():
                candidate = (files_dir / Path(str(raw)).name).resolve()
        else:
            candidate = (files_dir / default_name).resolve()
        inputs[field] = candidate.as_posix()

    for field, raw in list(inputs.items()):
        if field in DEFAULT_INPUT_FILES or not raw:
            continue
        candidate = Path(str(raw)).expanduser()
        if not candidate.is_absolute():
            candidate = (source_dir / candidate).resolve()
        inputs[field] = candidate.as_posix()

    geometry = result.get("geometry", {})
    if isinstance(geometry, dict):
        for field in ("vtk_file", "hdf5_file", "vtk_coeffs"):
            raw = geometry.get(field)
            if not raw:
                continue
            candidate = Path(str(raw)).expanduser()
            if not candidate.is_absolute():
                candidate = (source_dir / candidate).resolve()
            if not candidate.is_file():
                candidate = (files_dir / candidate.name).resolve()
            geometry[field] = candidate.as_posix()

    filenames["output"] = output_paths(run_dir)
    return result, tuple(warnings)


def output_paths(directory):
    """Only these locators change when a cached request needs a fresh run."""
    return {key: (directory / name).resolve().as_posix() for key, name in (
        ("save_path", "ephemeris.txt"), ("telemetry_path", "telemetry.txt"), ("output_info_path", "output_info.txt"))}
