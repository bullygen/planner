"""L2 spacecraft/svlbi: публичный JSON перехода над общим причинным replay.

Ожидаемое состояние проверяется, но не подставляется в native интегратор.
Для ненулевого времени требуется префикс. Вызовы выполняет существующий
SoapTwin, который проверяет динамику, ресурсы и выходную сетку SOAP.
"""

import json
import math
from copy import deepcopy
from functools import lru_cache
from pathlib import Path
from uuid import uuid4

from jsonschema import Draft202012Validator
from referencing import Registry

from mission_planner.domain import ExperimentIntent, ScheduleCandidate
from mission_planner.domain.plans import schedule_hash
from mission_planner.errors import PlannerError
from mission_planner.physics.astrometry.time import utc_time
from mission_planner.physics.units import convert_value, physical_unit
from mission_planner.plugins.scheduler.spacecraft.spacecraft_callbacks import SpacecraftCallbacks
from mission_planner.storage.local_project_store import digest

REQUEST_FORMAT = "spacecraft-transition-check-1.0"
RESULT_FORMAT = "spacecraft-transition-result-1.0"
STATE_UNITS = {"position_km": "km", "velocity_km_s": "km/s", "quaternion_wxyz": "1",
               "angular_velocity_body_rad_s": "rad/s", "wheel_momenta_nms": "N m s",
               "resources.battery_charge_ah": "A h", "resources.temperature_k": "K",
               "resources.propellant_kg": "kg", "resources.storage_used_bytes": "byte"}


@lru_cache(maxsize=2)
def _schema(format_id):
    """Доверенная поставляемая схема без разрешения внешних ссылок."""
    return json.loads(Path(__file__).with_name(format_id + ".schema.json").read_text(encoding="utf-8"))


def transition_schema(format_id=REQUEST_FORMAT):
    """Копия схемы для форм, DataProduct и внешнего Python клиента."""
    if format_id not in (REQUEST_FORMAT, RESULT_FORMAT):
        raise PlannerError("TRANSITION_SCHEMA_UNSUPPORTED", "Неизвестная схема перехода")
    return deepcopy(_schema(format_id))


def _finite(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


def _quaternion(value):
    """Не нормализовать повреждённый quaternion в якобы допустимое наведение."""
    return (isinstance(value, (list, tuple)) and len(value) == 4 and all(_finite(v) for v in value)
            and abs(math.sqrt(sum(v * v for v in value)) - 1.) <= 1e-6)


def transition_request(intent, *, goal_id, start_epoch, requested_duration_s, prefix=None,
                       expected_start_state=None, required_momentum_margin=None,
                       timeout_seconds=120., request_id=None):
    """Собрать данные запроса без запуска модели; prefix_ref связывает его точные байты."""
    try:
        goal = intent.goals.get(goal_id)
        target = goal.parameters["target_quaternion_wxyz"]
    except (KeyError, AttributeError) as error:
        raise PlannerError("TRANSITION_REQUEST_INVALID", "Нужна известная цель с quaternion") from error
    request = {"schema_version": REQUEST_FORMAT, "operation": "check_transition",
               "request_id": request_id or uuid4().hex, "intent": intent.to_dict(),
               "prefix": prefix.to_dict() if prefix is not None else None,
               "prefix_ref": schedule_hash(prefix) if prefix is not None else None,
               "state": {"time": start_epoch, "expected": deepcopy(expected_start_state)},
               "action": {"type": "slew_to_target", "goal_id": goal_id,
                          "target_quaternion": list(target), "requested_duration_s": requested_duration_s},
               "constraints": {"required_momentum_margin": deepcopy(required_momentum_margin)},
               "options": {"mode": "prefix_replay", "timeout_seconds": timeout_seconds}}
    _prepare(request)
    return request


def _prepare(request):
    """Сверить JSON, источники prefix, эпоху и единицы до обращения к twin."""
    try:
        for _ in json.JSONEncoder(allow_nan=False).iterencode(request):
            pass
        error = next(Draft202012Validator(_schema(REQUEST_FORMAT), registry=Registry()).iter_errors(request), None)
    except (TypeError, ValueError, OverflowError, RecursionError) as error:
        raise PlannerError("TRANSITION_REQUEST_INVALID", "Нужны конечные JSON данные") from error
    if error is not None:
        raise PlannerError("TRANSITION_REQUEST_INVALID", "Запрос не соответствует схеме",
                           path=list(error.absolute_path), reason=error.message)
    try:
        intent = ExperimentIntent.from_dict(deepcopy(request["intent"]))
        prefix = ScheduleCandidate.from_dict(deepcopy(request["prefix"])) if request["prefix"] is not None else None
        goal = intent.goals.get(request["action"]["goal_id"])
    except (KeyError, TypeError, ValueError, AttributeError) as error:
        raise PlannerError("TRANSITION_REQUEST_INVALID", "Нужны intent, цель и префикс поддерживаемых типов") from error
    if goal is None:
        raise PlannerError("TRANSITION_REQUEST_INVALID", "Цель отсутствует в intent")
    if not isinstance(intent, ExperimentIntent) or intent.scenario.scenario not in {"spacecraft", "svlbi"}:
        raise PlannerError("TRANSITION_REQUEST_INVALID", "Проверка относится к spacecraft/svlbi")
    start = float((utc_time(request["state"]["time"]) - utc_time(intent.scenario.epoch_utc)).to_value("sec"))
    duration = request["action"]["requested_duration_s"]
    quantum = intent.scenario.time_quantum_s
    if not _finite(duration) or not _finite(request["options"]["timeout_seconds"]) or not _finite(start):
        raise PlannerError("TRANSITION_TIME_INVALID", "Нужны конечные сроки")
    start_slots, duration_slots = start / quantum, duration / quantum
    if (not _finite(duration) or not _finite(request["options"]["timeout_seconds"])
            or not _finite(start) or start < -1e-6 or start + duration > intent.scenario.horizon_s + 1e-6
            or not _finite(start_slots) or not _finite(duration_slots)
            or abs(start_slots - round(start_slots)) > 1e-6
            or abs(duration_slots - round(duration_slots)) > 1e-6):
        raise PlannerError("TRANSITION_TIME_INVALID", "Переход должен помещаться в горизонт и базовую сетку")
    start = round(start / quantum) * quantum
    target, declared = request["action"]["target_quaternion"], goal.parameters.get("target_quaternion_wxyz")
    if not _quaternion(target) or not _quaternion(declared):
        raise PlannerError("TRANSITION_REQUEST_INVALID", "Нужен единичный quaternion w,x,y,z")
    if min(sum((a - b) ** 2 for a, b in zip(target, declared, strict=True)),
           sum((a + b) ** 2 for a, b in zip(target, declared, strict=True))) > 1e-16:
        raise PlannerError("TRANSITION_TARGET_MISMATCH", "Quaternion запроса отличается от цели")
    tolerance = goal.parameters.get("pointing_tolerance_rad")
    if not _finite(tolerance) or tolerance < 0:
        raise PlannerError("TRANSITION_REQUEST_INVALID", "Нужен конечный допуск наведения цели")
    if prefix is None:
        if request["prefix_ref"] is not None or start != 0.:
            raise PlannerError("TRANSITION_PREFIX_REQUIRED", "Ненулевой старт требует полного prefix, не snapshot restore")
    else:
        if not isinstance(prefix, ScheduleCandidate) or schedule_hash(prefix) != request["prefix_ref"]:
            raise PlannerError("TRANSITION_PREFIX_CHANGED", "Hash префикса не совпадает")
        if (abs(float((utc_time(prefix.scenario.epoch_utc) - utc_time(intent.scenario.epoch_utc)).to_value("sec"))) > 1e-9
                or prefix.scenario.frame != intent.scenario.frame
                or prefix.scenario.time_quantum_s != quantum
                or prefix.scenario.config != intent.scenario.config
                or prefix.scenario.profile.to_dict() != intent.scenario.profile.to_dict()):
            raise PlannerError("TRANSITION_PREFIX_CHANGED", "Префикс и запрос должны иметь одинаковую исходную модель")
        if any(action.get_end_s() > start + 1e-6 for action in prefix.actions):
            raise PlannerError("TRANSITION_PREFIX_INVALID", "Префикс содержит будущие или незавершённые действия")
        if any(action.name == "slew-to-" + goal.name for action in prefix.actions):
            raise PlannerError("TRANSITION_PREFIX_INVALID", "ID перехода уже занят в префиксе")
    margin = request["constraints"]["required_momentum_margin"]
    if margin is not None:
        if not _finite(margin["value"]):
            raise PlannerError("TRANSITION_MARGIN_INVALID", "Нужен конечный запас")
        unit = "1" if physical_unit(margin["unit"]).is_equivalent(physical_unit("1"), equivalencies=None) else "N m s"
        value = convert_value(margin["value"], margin["unit"], unit, field="required_momentum_margin")
        if value < 0 or unit == "1" and value > 1:
            raise PlannerError("TRANSITION_MARGIN_INVALID", "Неверная область требуемого запаса")
        margin = {"value": value, "unit": unit}
    if "earliest_start_utc" in request and abs(float((utc_time(request["earliest_start_utc"])
            - utc_time(request["state"]["time"])).to_value("sec"))) > 1e-6:
        raise PlannerError("TRANSITION_TIME_INVALID", "earliest_start_utc должен совпадать с выбранным стартом")
    if request.get("to_target", goal.target_id) != goal.target_id:
        raise PlannerError("TRANSITION_TARGET_MISMATCH", "to_target не соответствует цели")
    if request.get("from_target") is not None:
        pointed = [a for a in prefix.actions if a.parameters.get("target_quaternion_wxyz")] if prefix else []
        if not pointed or max(pointed, key=lambda a: a.get_end_s()).target_id != request["from_target"]:
            raise PlannerError("TRANSITION_TARGET_MISMATCH", "from_target не подтверждён префиксом")
    return intent, prefix, goal, start, duration, margin


def _initial_state(scenario):
    """Только объявленные начальные значения; отсутствующие компоненты остаются null."""
    payload = scenario.config.get("soap_payload", {})
    body = payload.get("spacecraft", {})
    vector = body.get("state_vector")
    state = {"position_km": vector[:3] if isinstance(vector, list) and len(vector) == 6 else None,
             "velocity_km_s": vector[3:] if isinstance(vector, list) and len(vector) == 6 else None,
             "quaternion_wxyz": deepcopy(body.get("quaternion")),
             "angular_velocity_body_rad_s": deepcopy(body.get("angular_velocity")),
             "wheel_momenta_nms": None, "resources": {}}
    wheels = payload.get("control_systems", {}).get("reaction_wheels", {})
    if wheels.get("parameters"):
        try:
            state["wheel_momenta_nms"] = [group["inertia"][2] * speed for group in wheels["parameters"]
                                           for speed in group["initial_speed"]]
        except (KeyError, TypeError, IndexError):
            state["wheel_momenta_nms"] = None
    resources = scenario.config.get("resources", {})
    for key, group, field in (("battery_charge_ah", "battery", "initial_charge_ah"),
                              ("temperature_k", "thermal", "initial_temperature_k"),
                              ("storage_used_bytes", "storage", "initial_used_bytes")):
        source = resources.get(group) or {}
        state["resources"][key] = deepcopy(source.get(field))
    state["resources"]["propellant_kg"] = resources.get("initial_propellant_kg")
    return state


def _matches(expected, actual):
    """Ожидаемый snapshot — assertion, не команда заменить состояние интегратора."""
    if isinstance(expected, dict):
        return isinstance(actual, dict) and all(key in actual and _matches(value, actual[key])
                                                for key, value in expected.items())
    if isinstance(expected, list):
        return isinstance(actual, (list, tuple)) and len(expected) == len(actual) and all(
            _matches(left, right) for left, right in zip(expected, actual, strict=True))
    if type(expected) is bool or type(actual) is bool:
        return type(expected) is type(actual) and expected == actual
    return expected == actual


def _momentum_margin(constraint, before, after, margins, scenario):
    """Покомпонентный запас на native сетке с отдельным включением начального состояния."""
    if constraint is None:
        return None
    limits = scenario.config.get("wheel_momentum_limits_nms", [])
    initial = before.get("wheel_momenta_nms")
    final = after.get("wheel_momenta_nms")
    available = (limits and isinstance(initial, (list, tuple)) and isinstance(final, (list, tuple))
                 and len(initial) == len(final) == len(limits))
    values = []
    if available:
        for i, limit in enumerate(limits):
            channel = margins.get(f"wheel_{i+1}_margin_nms", {})
            if (not _finite(limit) or limit <= 0 or not _finite(initial[i]) or not _finite(final[i])
                    or not _finite(channel.get("value"))):
                available = False
                break
            measured = convert_value(channel["value"], channel.get("unit"), "N m s", field=f"wheel_{i+1}")
            value = min(limit - abs(initial[i]), limit - abs(final[i]), measured)
            values.append(value / limit if constraint["unit"] == "1" else value)
    return {"required": constraint["value"], "value": min(values) if available else None,
            "per_wheel": values if available else None, "unit": constraint["unit"],
            "scope": "sampled_with_initial_state", "status": "known" if available else "unknown"}


def check_transition(request, *, twin=None):
    """Исполнить один bounded candidate через тот же replay, который вызывает GDS."""
    intent, prefix, goal, start, duration, constraint = _prepare(request)
    from mission_planner.plugins.twin.spacecraft.soap_twin import SoapTwin
    scenario = intent.scenario.clone()
    scenario.config = dict(scenario.config, soap_timeout_s=request["options"]["timeout_seconds"])
    goals = intent.goals.get_items()
    index = next(i for i, item in enumerate(goals) if item.name == goal.name)
    callbacks = SpacecraftCallbacks(scenario, goals, twin=twin or SoapTwin(), prefix=prefix,
                                    constraint_goals=goals)
    report = {"schema_version": RESULT_FORMAT, "request_id": request["request_id"],
              "request_hash": digest(request), "status": "UNKNOWN", "feasible": False,
              "validity_scope": "structural", "start_epoch": request["state"]["time"],
              "prefix_ref": request["prefix_ref"], "start_state": None, "end_state": None,
              "state_units": deepcopy(STATE_UNITS), "requested_duration": duration,
              "realized_duration": None, "required_duration": None, "duration_s": None, "duration_unit": "s",
              "margin": None, "dynamic_margins": {}, "required_auxiliary_actions": None,
              "issues": [], "binary_hash": None, "model_identity": None, "native_run_ids": [],
              "measurement_source": {"method": "prefix_replay", "stateful_restore": False},
              "twin_evaluations": 0, "recheck_full_plan_required": True}
    before = _initial_state(scenario) if start == 0 else None
    try:
        if start:
            prior = callbacks.replay([], start, evidence=True, measurement_start_s=start)
            before = prior["final_state"]
            evidence = prior.get("evidence", {})
            if evidence.get("run_id"):
                report["native_run_ids"].append(evidence["run_id"])
            if not prior["success"]:
                report["start_state"] = deepcopy(before)
                if prior["computation_status"] in {"STRUCTURAL_INVALID", "SUCCESS", "INFEASIBLE"}:
                    report["status"] = "INVALID"
                report["issues"] = [{"code": code, "stage": "prefix"} for code in prior["violations"]]
                report["issues"].append({"code": prior["computation_status"], "stage": "prefix"})
                return report
        report["start_state"] = deepcopy(before)
        report["measurement_source"]["start_state"] = "declared_initial_state" if start == 0 else "prefix_replay"
        expected = request["state"]["expected"]
        if expected is not None and not _matches(expected, before):
            report["issues"].append({"code": "TRANSITION_STATE_MISMATCH", "stage": "start_state"})
            return report
        outcome = callbacks.replay([(-index - 1, start, duration)], start + duration,
                                   evidence=True, measurement_start_s=start)
        native = outcome.get("evidence", {})
        report.update(end_state=deepcopy(outcome["final_state"]), model_identity=outcome["model_identity"],
                      dynamic_margins=deepcopy(outcome.get("margins", {})), binary_hash=native.get("binary_hash"))
        if native.get("binary_hash") and native.get("inputs_unchanged") is True:
            report["validity_scope"] = "SOAP_dynamic"
        report["measurement_source"]["end_state"] = native.get("measurement_source", "unavailable")
        report["issues"] = [*deepcopy(native.get("issues", [])),
                            *deepcopy(outcome.get("violation_details", []))]
        if not report["issues"]:
            report["issues"] = [{"code": code, "stage": "candidate"} for code in outcome["violations"]]
        if native.get("run_id"):
            report["native_run_ids"].append(native["run_id"])
        durations = [row for row in native.get("action_durations", []) if row["goal_id"] == "slew-to-" + goal.name]
        if len(durations) == 1:
            measured = durations[0]
            report["measurement_source"]["duration"] = measured["measurement_source"]
            report["required_duration"] = outcome.get("realized_durations", {}).get(measured["goal_id"])
            if measured["is_observed"] and outcome["success"]:
                report["realized_duration"] = measured["native_reported_duration_s"]
        report["margin"] = _momentum_margin(constraint, before, outcome["final_state"],
                                             report["dynamic_margins"], scenario)
        if outcome["computation_status"] == "STRUCTURAL_INVALID":
            report["status"] = "INVALID"
        elif outcome["computation_status"] not in ("SUCCESS", "INFEASIBLE"):
            report["issues"].append({"code": outcome["computation_status"], "stage": "computation"})
        elif not outcome["success"]:
            report["status"] = "INVALID"
        elif (not _quaternion(outcome["final_state"].get("quaternion_wxyz"))
              or not isinstance(outcome["final_state"].get("angular_velocity_body_rad_s"), (list, tuple))
              or len(outcome["final_state"]["angular_velocity_body_rad_s"]) != 3
              or not all(_finite(value) for value in outcome["final_state"]["angular_velocity_body_rad_s"])):
            report["issues"].append({"code": "TRANSITION_STATE_INVALID", "stage": "end_state"})
        elif not callbacks.aligned(outcome["final_state"], goal):
            report["status"] = "INVALID"
            report["issues"].append({"code": "TRANSITION_ENDPOINT_UNCONFIRMED", "stage": "candidate"})
        elif (not native.get("binary_hash") or native.get("inputs_unchanged") is not True
              or native.get("status") != "SUCCESS" or len(durations) != 1
              or not _finite(report["realized_duration"])):
            report["issues"].append({"code": "TRANSITION_NATIVE_EVIDENCE_MISSING", "stage": "provenance"})
        elif report["margin"] is not None and report["margin"]["value"] is None:
            report["issues"].append({"code": "TRANSITION_MARGIN_UNKNOWN", "stage": "margin"})
        elif report["margin"] is not None and report["margin"]["value"] < constraint["value"]:
            report["status"] = "INVALID"
            report["issues"].append({"code": "TRANSITION_MOMENTUM_MARGIN", "stage": "margin"})
        else:
            report.update(status="VALID", feasible=True, validity_scope="SOAP_dynamic", duration_s=duration,
                          required_auxiliary_actions=[])
        return report
    except PlannerError as error:
        if error.code not in {"COMPUTE_BUDGET", "COMPUTE_BUDGET_EXHAUSTED", "PROVENANCE_INPUT_CHANGED",
                              "TRANSITION_OUTPUT_INVALID"}:
            raise
        report["issues"].append({"code": error.code, "stage": "replay", "message": str(error)})
        return report
    finally:
        report["twin_evaluations"] = callbacks.native_evaluations
