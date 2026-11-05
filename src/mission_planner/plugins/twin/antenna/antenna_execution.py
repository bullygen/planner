"""Только antennaarray: неизменяемая история и checkpoint управляемой остановки.

История отделена от будущих Goals/Actions: новые ограничения привода не
переписывают уже исполненные сканы. SOAP и ресурсы КА здесь не используются.
"""

import math

from mission_planner.errors import PlannerError
from mission_planner.storage.local_project_store import digest

SCHEMA = "antenna-execution-1.0"
HISTORY_FIELDS = ("completed_actions", "interrupted_scans", "telemetry", "events")


def execution_identity(record):
    """Одинаковое содержимое при inline истории и её ленивом ArtifactRef."""
    return {key: value for key, value in record.items() if key not in ("sha256", "history", "payload_refs")}


def seal_execution(record):
    """История адресуется по содержимому; metadata не требует её копирования."""
    record["content_fields"] = ["history"]
    record["history_sha256"] = digest(record["history"])
    record["history_summary"] = {key: len(record["history"][key]) for key in HISTORY_FIELDS}
    record["sha256"] = digest(execution_identity(record))
    return record


def execution_checkpoint(scenario, *, require_history=False):
    """Проверить целостность сериализованного checkpoint до использования L2/L3."""
    value = scenario.config.get("antenna_execution")
    if value is None:
        return None
    if scenario.scenario != "antennaarray" or not isinstance(value, dict) or value.get("schema") != SCHEMA:
        raise PlannerError("ANTENNA_HISTORY_INVALID", "Checkpoint предназначен только для antennaarray")
    if value.get("sha256") != digest(execution_identity(value)):
        raise PlannerError("ANTENNA_HISTORY_MODIFIED", "История исполнения или checkpoint изменены")
    history = value.get("history")
    references = value.get("payload_refs", {})
    history_ref = references.get("history")
    if hasattr(history_ref, "to_dict"):
        history_ref = history_ref.to_dict()
    if history:
        if digest(history) != value.get("history_sha256"):
            raise PlannerError("ANTENNA_HISTORY_MODIFIED", "Содержимое истории не соответствует checkpoint")
    elif not isinstance(history_ref, dict) or history_ref.get("sha256") != value.get("history_sha256"):
        raise PlannerError("ANTENNA_HISTORY_INVALID", "Нет истории или проверяемой ссылки на неё")
    elif require_history:
        raise PlannerError("ANTENNA_HISTORY_NOT_MATERIALIZED", "Загрузите историю через planner.materialize перед её использованием")
    try:
        if not all(type(value[key]) in (int, float) and math.isfinite(value[key]) for key in ("at_s", "resume_s")):
            raise ValueError("time")
        if not 0 <= value["at_s"] <= value["resume_s"]:
            raise ValueError("order")
        station_ids = {station["station_id"] for station in scenario.config["stations"]}
        if set(value["resume_states"]) != station_ids or set(value["stop_profiles"]) != station_ids:
            raise ValueError("stations")
        from mission_planner.physics.antenna.antenna_counters import long_slew_count
        from mission_planner.physics.antenna.antenna_counters import long_slew_threshold
        thresholds = {s["station_id"]: long_slew_threshold(s) for s in scenario.config["stations"]}
        if value.get("long_slew_thresholds_deg", dict.fromkeys(station_ids)) != thresholds:
            raise ValueError("long slew definition changed")
        for station in scenario.config["stations"]:
            state = value["resume_states"][station["station_id"]]
            count = long_slew_count(station, state)
            if long_slew_count(station, value["snapshot"]["states"][station["station_id"]]) != count:
                raise ValueError("braking changed completed slew count")
            if any(not math.isfinite(state[field]) for field in ("az_deg", "el_deg", "az_velocity_deg_s", "el_velocity_deg_s", "ready_s", "cumulative_slew_deg")):
                raise ValueError("state")
            if state["ready_s"] != value["resume_s"] or state["az_velocity_deg_s"] != 0. or state["el_velocity_deg_s"] != 0.:
                raise ValueError("recovery incomplete")
        if history and (not all(isinstance(history[key], list) for key in HISTORY_FIELDS)
                        or value["history_summary"] != {key: len(history[key]) for key in HISTORY_FIELDS}):
            raise ValueError("history")
    except (KeyError, TypeError, ValueError) as error:
        raise PlannerError("ANTENNA_HISTORY_INVALID", "Неполная история или состояние управляемой остановки") from error
    return value


def completed_history_actions(scenario):
    """Прошлые полные scans для L4; прерванный scan хранится отдельно без success."""
    checkpoint = execution_checkpoint(scenario, require_history=True)
    if checkpoint is None:
        return []
    from mission_planner.domain.models import Action
    return [Action.from_dict(record) for record in checkpoint["history"]["completed_actions"]]
