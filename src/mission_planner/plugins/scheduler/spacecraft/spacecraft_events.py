"""Spacecraft, §30 vision_spacecraft: ToO → immutable past → локальный L2/L3.

Модуль не входит в antennaarray. Текущее состояние — реальные отсчёты L3;
SOAP продолжает расчёт replay из исходной эпохи, не из неполного checkpoint.
"""

import math
from copy import deepcopy
from datetime import datetime, timezone

from mission_planner.domain import DynamicConstraintFeedback, TimeWindow
from mission_planner.domain.plans import advance_horizon, require_checked, schedule_hash
from mission_planner.errors import PlannerError
from mission_planner.plugins.scheduler.spacecraft.spacecraft_mission import observation_goal
from mission_planner.storage.local_project_store import digest


def prepare_target_event(schedule, event, *, window_s, goal_ids=None):
    """Создать DRAFT и receipt, сохранив начатые действия и границы окна.

target содержит source, duration_s, windows_s, contract, orientation, optional.
Обязательность и научная ценность задаются явно: срочность не заменяет priority.
"""
    require_checked(schedule)
    if schedule.scenario.scenario != "spacecraft" or not isinstance(event, dict) or event.get("type") != "add_target_of_opportunity":
        raise PlannerError("MISSION_EVENT_UNSUPPORTED", "Эта операция добавляет ToO в сценарий spacecraft")
    if schedule.diagnostics.get("check_level") != "dynamics":
        raise PlannerError("EVENT_STATE_UNAVAILABLE", "Сначала выполните физическую проверку исходного расписания")
    try:
        timestamp = datetime.fromisoformat(event["at_utc"].replace("Z", "+00:00"))
        epoch = datetime.fromisoformat(schedule.scenario.epoch_utc.replace("Z", "+00:00"))
        if timestamp.tzinfo is None or epoch.tzinfo is None or timestamp.utcoffset().total_seconds() != 0:
            raise ValueError("UTC required")
        at_s = (timestamp - epoch).total_seconds()
        # UTC leap seconds нельзя смешивать с datetime-часами текущего SOAP.
        from astropy.time import Time
        if not math.isclose((Time(timestamp) - Time(epoch)).sec, at_s, abs_tol=1e-6, rel_tol=0):
            raise ValueError("leap-second interval")
    except (KeyError, TypeError, ValueError) as exc:
        raise PlannerError("MISSION_EVENT_TIME_INVALID", "Задайте ISO UTC с Z; интервал с leap second пока не поддержан SOAP") from exc
    if not schedule.scenario.config.get("past_until_s", 0.) <= at_s < schedule.scenario.horizon_s:
        raise PlannerError("MISSION_EVENT_TIME_INVALID", "Событие должно находиться в незавершённой части горизонта")
    samples = [deepcopy(row) for row in schedule.state_trace
               if math.isclose(row.get("time_s", -math.inf), at_s, rel_tol=0, abs_tol=1e-7)]
    if not samples:
        raise PlannerError("EVENT_STATE_UNAVAILABLE", "В момент события нет отсчёта L3; повторите проверку с подходящим output_step", at_s=at_s)
    candidate = advance_horizon(schedule, at_s, name="target-event")
    try:
        target = deepcopy(event["target"])
        source = target["source"]
        if not isinstance(source["source_id"], str) or not source["source_id"] or not isinstance(target["optional"], bool):
            raise ValueError("source/optional")
        if not isinstance(source.get("low_priority_too"), bool):
            raise ValueError("low_priority_too")
        if source["low_priority_too"] and not target["optional"]:
            raise ValueError("low-priority ToO must be optional")
        windows = [TimeWindow(name=f"too-window-{i}", start_s=a, end_s=b) for i, (a, b) in enumerate(target["windows_s"])]
        if any(w.start_s < at_s or w.end_s > schedule.scenario.horizon_s for w in windows):
            raise ValueError("past/horizon")
        goal = observation_goal(source, duration_s=target["duration_s"], windows=windows,
                                contract=target["contract"], orientation=target["orientation"],
                                time_quantum_s=schedule.scenario.time_quantum_s, optional=target["optional"])
    except (KeyError, TypeError, ValueError) as exc:
        raise PlannerError("MISSION_EVENT_TARGET_INVALID", "Задайте источник ToO, окна, экспозицию и физический контракт; low-priority ToO должен допускать пропуск") from exc
    if goal.name in {g.name for g in candidate.goals.get_items()}:
        raise PlannerError("MISSION_EVENT_DUPLICATE", "Цель уже зарегистрирована в этом плане")
    catalogue = candidate.scenario.config["sources"]
    matching = [s for s in catalogue if s["source_id"] == source["source_id"]]
    if matching and matching != [source]:
        raise PlannerError("MISSION_EVENT_SOURCE_CONFLICT", "Событие не может менять существующую запись каталога")
    if not matching:
        catalogue.append(deepcopy(source))
    candidate.goals.add(goal)
    from mission_planner.plugins.scheduler.window import PlanningWindow
    if (not isinstance(window_s, (list, tuple)) or len(window_s) != 2
            or any(type(value) not in (int, float) or not math.isfinite(value) for value in window_s)):
        raise PlannerError("PLANNING_WINDOW_INVALID", "Задайте две границы окна repair")
    selected = list(goal_ids) if goal_ids is not None else [a.goal_id for a in candidate.actions
        if window_s[0] <= a.start_s < window_s[1] and not a.locked and not a.parameters.get("generated_transition")]
    if goal.name not in selected:
        selected.append(goal.name)
    window = PlanningWindow.prepare(candidate, *window_s, goal_ids=selected)
    receipt = {"event": deepcopy(event), "event_hash": digest(event), "at_s": at_s,
               "at_utc": timestamp.astimezone(timezone.utc).isoformat(),
               "parent_schedule": schedule.name, "parent_checked_hash": schedule.checked_hash,
               "state_samples": samples, "state_samples_hash": digest(samples),
               "state_source": "parent-L3-exact-samples; full-prefix-replay-required",
               "window_s": [window.start_s, window.end_s], "goal_ids": sorted(selected), "target_goal_id": goal.name,
               "preserved_actions_hash": digest([a.to_dict() for a in window.preserved]),
               "draft_schedule_hash": schedule_hash(candidate)}
    return candidate, receipt


def repair_target_event(candidate, receipt, scheduler):
    """L2 использует полный prefix; L3 перепроверяет также неизменённое будущее."""
    caps = scheduler.spec.capabilities
    if not caps.get("local_window") or not caps.get("block_configuration_revalidation"):
        raise PlannerError("ENGINE_CAPABILITY_MISSING", "ToO требует scheduler с локальным repair и повторной физической проверкой блоков")
    result = scheduler.repair(candidate, DynamicConstraintFeedback(name="target-event"),
                              window_s=receipt["window_s"], goal_ids=receipt["goal_ids"],
                              revalidate_block_configuration=True)
    updated = deepcopy(receipt)
    updated["outcome"] = ("scheduled" if any(a.goal_id == receipt["target_goal_id"] for a in result.actions)
                          else "skipped") if result.status == "FEASIBLE" else "unconfirmed"
    updated["history"] = "full-prefix-replay"
    result.diagnostics["mission_event"] = updated
    result.parent_ref = receipt["parent_schedule"]
    return result
