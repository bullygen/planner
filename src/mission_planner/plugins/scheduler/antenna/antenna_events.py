"""Antennaarray §22: событие → история → управляемая остановка → будущий repair.

Подтверждённое прошлое хранится отдельно; L2/L3 продолжаются с физического
checkpoint. Прерванный scan сохраняется как interrupted, без выдуманного
качества неполной экспозиции; исходная цель остаётся для повторного наблюдения.
"""

import math
from copy import deepcopy

from mission_planner.domain import DynamicConstraintFeedback, Goals, ScheduleCandidate
from mission_planner.plugins.twin.antenna.antenna_execution import SCHEMA
from mission_planner.plugins.twin.antenna.antenna_execution import execution_checkpoint
from mission_planner.plugins.twin.antenna.antenna_execution import seal_execution
from mission_planner.domain.plans import require_checked, schedule_hash
from mission_planner.errors import PlannerError
from mission_planner.physics.antenna.antenna import available
from mission_planner.physics.antenna.antenna_motion import braking_motion
from mission_planner.physics.antenna.antenna_motion import require_axis_limits
from mission_planner.plugins.twin.antenna.antenna_state import antenna_state_at
from mission_planner.storage.local_project_store import digest


def antenna_event_offset(scenario, timestamp):
    """UTC преобразуется в SI-секунды по Astropy, как часы антенной геометрии."""
    from mission_planner.physics.astrometry.time import utc_time
    try:
        result = float((utc_time(timestamp) - utc_time(scenario.epoch_utc)).sec)
    except (ValueError, TypeError, PlannerError) as error:
        raise PlannerError("ANTENNA_EVENT_TIME_INVALID", "Не удалось прочитать время UTC") from error
    if not math.isfinite(result):
        raise PlannerError("ANTENNA_EVENT_TIME_INVALID", "Время должно быть конечным")
    # Устраняем только погрешность преобразования JD при точном целочисленном
    # SI offset; произвольное событие не округляется на сетку планировщика.
    nearest = round(result)
    return float(nearest) if abs(result - nearest) < 1e-8 else result


def _apply_event(scenario, event, at_s):
    """Меняется будущая конфигурация; история использует сохранённые состояния."""
    config = scenario.config
    stations = {station["station_id"]: station for station in config["stations"]}
    sources = {source["source_id"]: source for source in config["sources"]}
    kind = event["type"]
    if kind in ("station_outage", "source_disable"):
        id_field, records = ("station_ids", stations) if kind == "station_outage" else ("source_ids", sources)
        if set(event) - {"type", "at_utc", "end_utc", id_field}:
            raise PlannerError("ANTENNA_EVENT_TARGET_INVALID", "Неизвестные поля события недоступности")
        selected = event.get(id_field)
        if (not isinstance(selected, list) or not selected or any(not isinstance(key, str) for key in selected)
                or len(set(selected)) != len(selected) or set(selected) - records.keys()):
            raise PlannerError("ANTENNA_EVENT_TARGET_INVALID", "Укажите уникальные существующие ID станций или источников")
        end_s = antenna_event_offset(scenario, event.get("end_utc"))
        if end_s <= at_s:
            raise PlannerError("ANTENNA_EVENT_TIME_INVALID", "Конец недоступности должен быть позже события")
        for key in selected:
            records[key].setdefault("observation_unavailable", []).append([at_s, end_s])
    elif kind == "slew_performance_change":
        key = event.get("station_id")
        fields = {f"max_{axis}_speed_deg_s" for axis in ("az", "el")} | {f"{axis}_acceleration_deg_s2" for axis in ("az", "el")}
        changed = fields & event.keys()
        if key not in stations or not changed or set(event) - fields - {"type", "at_utc", "station_id"}:
            raise PlannerError("ANTENNA_EVENT_TARGET_INVALID", "Укажите station_id и новые пределы скорости/ускорения")
        for field in changed:
            value = event[field]
            if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
                raise PlannerError("DRIVE_PARAMETERS_INVALID", "Новые пределы должны быть положительными конечными числами")
            stations[key][field] = value
    else:
        raise PlannerError("ANTENNA_EVENT_UNSUPPORTED", "Поддерживаются station_outage, source_disable и slew_performance_change")


def _stop(scenario, snapshot):
    """Остановить управляемые оси с новым доступным A, сохранив исходные q/v."""
    profiles, final = {}, {}
    resume = snapshot["at_s"]
    for station in scenario.config["stations"]:
        key, motions = station["station_id"], {}
        state = snapshot["states"][key]
        for axis in ("az", "el"):
            motions[axis] = require_axis_limits(braking_motion(state[axis + "_deg"],
                state[axis + "_velocity_deg_s"], station[axis + "_acceleration_deg_s2"]), station[axis + "_limits_deg"])
        end_s = snapshot["at_s"] + max(motion.duration_s for motion in motions.values())
        if end_s > snapshot["at_s"] and not available(station, snapshot["at_s"], end_s):
            raise PlannerError("ANTENNA_CONTROL_UNAVAILABLE", "Для управляемого торможения нужен доступный привод", station_id=key)
        profiles[key] = {axis: motion.record() for axis, motion in motions.items()}
        profiles[key]["initial_above_new_speed_limit"] = [axis for axis in ("az", "el")
            if abs(state[axis + "_velocity_deg_s"]) > station["max_" + axis + "_speed_deg_s"]]
        final[key] = {axis + "_deg": motion.state(motion.duration_s)["position_deg"] for axis, motion in motions.items()}
        # Терминальное условие модели braking — именно v=0, а не отсечение
        # исходной скорости. Положение уже получено интегрированием торможения.
        final[key].update(az_velocity_deg_s=0., el_velocity_deg_s=0., tracking_source_id=None,
                          long_slew_count=state.get("long_slew_count"),
                          cumulative_slew_deg=state["cumulative_slew_deg"] + sum(m.state(m.duration_s)["path_deg"] for m in motions.values()))
        resume = max(resume, end_s)
    for state in final.values():
        state["ready_s"] = resume
    return profiles, final, resume


def validate_antenna_event(scenario, event):
    """Проверить UTC/поля события без кинематики; вернуть время и новый snapshot."""
    if scenario.scenario != "antennaarray" or not isinstance(event, dict) or "type" not in event:
        raise PlannerError("ANTENNA_EVENT_UNSUPPORTED", "Нужны antennaarray и событие")
    at_s = antenna_event_offset(scenario, event.get("at_utc"))
    if not scenario.config.get("past_until_s", 0.) <= at_s < scenario.horizon_s:
        raise PlannerError("ANTENNA_EVENT_TIME_INVALID", "Событие должно находиться в незавершённой части горизонта")
    updated = scenario.clone()
    _apply_event(updated, event, at_s)
    return at_s, updated


def prepare_antenna_event(schedule, event, *, release_future_locks=False):
    """Создать будущий DRAFT и плоскую историю без рекурсивных копий прошлых планов."""
    require_checked(schedule)
    if type(release_future_locks) is not bool:
        raise PlannerError("ANTENNA_EVENT_LOCK_POLICY_INVALID", "release_future_locks должно быть true или false")
    at_s, scenario = validate_antenna_event(schedule.scenario, event)
    snapshot = antenna_state_at(schedule, at_s)
    profiles, states, resume = _stop(scenario, snapshot)
    previous = execution_checkpoint(schedule.scenario, require_history=True)
    history = deepcopy(previous["history"]) if previous else {key: [] for key in ("completed_actions", "interrupted_scans", "telemetry", "events")}
    completed, interrupted, future = [], [], []
    for action in schedule.actions:
        if action.get_end_s() <= at_s:
            completed.append(action)
        elif action.start_s < at_s:
            interrupted.append(action)
        else:
            future.append(action.clone())
    history["completed_actions"].extend(action.to_dict() for action in completed)
    for action in interrupted:
        history["interrupted_scans"].append({"action": action.to_dict(), "observed_until_s": at_s,
            "elapsed_s": at_s - action.start_s, "status": "interrupted", "science_status": "not_assessed",
            "event_hash": digest(event)})
    completed_names = {action.name for action in completed}
    history["telemetry"].extend(deepcopy(row) for row in schedule.state_trace if row["action_id"] in completed_names)
    history["events"].append({"event": deepcopy(event), "at_s": at_s, "resume_s": resume,
                               "parent_schedule": schedule.name, "parent_checked_hash": schedule.checked_hash,
                               "snapshot_hash": snapshot["states_hash"], "states": deepcopy(snapshot["states"]),
                               "stop_profiles": deepcopy(profiles), "resume_states": deepcopy(states)})
    completed_goals = {action.goal_id for action in completed}
    goals = Goals(name="future-goals")
    for goal in schedule.goals.get_items():
        if goal.name not in completed_goals:
            goals.add(goal.clone())
    # Источник прерванного scan остаётся полной неудовлетворённой целью.
    # Её размещение заново выбирает L2; прошедшая экспозиция не суммируется
    # с новой без отдельного контракта научного прибора.
    affected = {action.name for action in [*completed, *interrupted]}
    blocks = []
    for placement in schedule.blocks:
        names = set(placement.action_map.values())
        if names <= completed_names:
            continue
        if names & affected and not release_future_locks:
            raise PlannerError("ANTENNA_EVENT_INTERRUPTS_BLOCK", "Событие прерывает блок; для нового future segment явно разрешите release_future_locks", block=placement.name)
        if not release_future_locks:
            blocks.append(placement.clone())
    if release_future_locks:
        for action in future:
            action.locked, action.block_id = False, None
    elif any(action.locked for action in interrupted):
        raise PlannerError("ANTENNA_EVENT_INTERRUPTS_BLOCK", "Событие прерывает locked scan; явно разрешите release_future_locks")
    first_slot = math.ceil(resume / scenario.time_quantum_s) * scenario.time_quantum_s
    invalidated = [action.goal_id for action in future if action.start_s < first_slot and not action.locked]
    future = [action for action in future if action.start_s >= first_slot or action.locked]
    from mission_planner.physics.antenna.antenna_counters import long_slew_threshold
    checkpoint = seal_execution({"schema": SCHEMA, "event": deepcopy(event), "at_s": at_s, "resume_s": resume,
        "long_slew_thresholds_deg": {s["station_id"]: long_slew_threshold(s) for s in scenario.config["stations"]},
        "parent_schedule": schedule.name, "parent_checked_hash": schedule.checked_hash,
        "snapshot": snapshot, "stop_profiles": profiles, "resume_states": states, "history": history})
    scenario.config.update(antenna_execution=checkpoint, past_until_s=at_s,
                           locked_actions=[action.to_dict() for action in future if action.locked])
    draft = ScheduleCandidate(name="antenna-event", scenario=scenario, goals=goals, actions=future, blocks=blocks,
                              parent_ref=schedule.name, repaired_decisions=deepcopy(schedule.repaired_decisions))
    if "omit_goal_ids" in draft.repaired_decisions:
        remaining = {goal.name for goal in goals.get_items()}
        draft.repaired_decisions["omit_goal_ids"] = [key for key in draft.repaired_decisions["omit_goal_ids"] if key in remaining]
    receipt = {"event": deepcopy(event), "event_hash": digest(event), "at_s": at_s, "resume_s": resume,
               "parent_schedule": schedule.name, "parent_checked_hash": schedule.checked_hash,
               "checkpoint_hash": checkpoint["sha256"], "interrupted_goal_ids": [a.goal_id for a in interrupted],
               "invalidated_goal_ids": invalidated,
               "release_future_locks": bool(release_future_locks), "draft_schedule_hash": schedule_hash(draft)}
    draft.diagnostics["antenna_event"] = receipt
    return draft, receipt


def repair_antenna_event(draft, receipt, scheduler, *, window_s, goal_ids=None):
    """Перепланировать выбранное будущее, сохраняя физический checkpoint и историю."""
    checkpoint = execution_checkpoint(draft.scenario)
    if checkpoint is None or checkpoint["sha256"] != receipt["checkpoint_hash"]:
        raise PlannerError("ANTENNA_HISTORY_MODIFIED", "Repair получил другой checkpoint")
    if (not isinstance(window_s, (list, tuple)) or len(window_s) != 2
            or any(type(value) not in (int, float) or not math.isfinite(value) for value in window_s)
            or not receipt["resume_s"] <= window_s[0] < window_s[1] <= draft.scenario.horizon_s
            or any(abs(value / draft.scenario.time_quantum_s - round(value / draft.scenario.time_quantum_s)) > 1e-8 for value in window_s)):
        raise PlannerError("ANTENNA_EVENT_WINDOW_INVALID", "Окно repair должно начинаться после окончания управляемого торможения", resume_s=receipt["resume_s"])
    selected = list(goal_ids) if goal_ids is not None else [goal.name for goal in draft.goals.get_items()
        if goal.name not in {a.goal_id for a in draft.actions if a.locked or not window_s[0] <= a.start_s < window_s[1]}]
    for goal_id in receipt["interrupted_goal_ids"]:
        if goal_id not in selected:
            selected.append(goal_id)
    if selected:
        caps = scheduler.spec.capabilities
        if not caps.get("local_window") or not caps.get("block_configuration_revalidation") or not caps.get("physical_checks"):
            raise PlannerError("ENGINE_CAPABILITY_MISSING", "Событийный repair требует локального L2 и физической перепроверки L3")
        result = scheduler.repair(draft, DynamicConstraintFeedback(name="antenna-event"), window_s=window_s,
                                  goal_ids=selected, revalidate_block_configuration=True)
    else:
        from mission_planner.plugins.scheduler.checker import check_schedule
        result = check_schedule(draft, dynamics=True, revalidate_block_configuration=True)
    if execution_checkpoint(result.scenario)["sha256"] != checkpoint["sha256"]:
        raise PlannerError("ANTENNA_HISTORY_MODIFIED", "Планировщик изменил зафиксированную историю")
    if result.status == "FEASIBLE":
        require_checked(result)
        if result.diagnostics.get("check_level") != "dynamics":
            raise PlannerError("PLAN_RECHECK_REQUIRED", "Событийное продолжение не прошло физическую проверку")
    result.parent_ref = receipt["parent_schedule"]
    result.diagnostics["antenna_event"] = dict(receipt, window_s=list(window_s), goal_ids=selected,
                                               outcome="repaired" if result.status == "FEASIBLE" else "unconfirmed")
    return result
