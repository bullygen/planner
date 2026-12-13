"""Shared rules for spacecraft momentum dumps and their stabilization."""

import math

from planner.errors import PlannerError

PROPULSION_KINDS = {"momentum_dump", "stabilize_after_dump"}
DUMP_FAILURE_KIND = 'dump_long_stabilization'


def repair_duration(required_s, quantum_s):
    """Round up a duration for rescheduling. Keep the original value in telemetry."""
    return math.ceil((required_s - 1e-8) / quantum_s) * quantum_s


def stabilization_after_dump(delta_v_mm_s, *, policy):
    """User-declared requirement: offset_s + slope_s_per_mm_s * measured Δv."""
    if type(delta_v_mm_s) not in (int, float) or not math.isfinite(delta_v_mm_s) or delta_v_mm_s < 0:
        raise PlannerError("DUMP_INVALID", "Δv разгрузки должна быть конечной и неотрицательной")
    if (not isinstance(policy, dict) or set(policy) != {'offset_s', 'slope_s_per_mm_s'}
            or any(type(value) not in (int, float) or not math.isfinite(value) or value < 0
                   for value in policy.values())):
        raise PlannerError("DUMP_INVALID", "Укажите неотрицательные offset_s и slope_s_per_mm_s")
    result = policy['offset_s'] + policy['slope_s_per_mm_s'] * delta_v_mm_s
    if not math.isfinite(result):
        raise PlannerError("DUMP_INVALID", "Требование стабилизации выходит за численный диапазон")
    return result


def propulsion_actions(schedule):
    """Выделить команды КА; переименование kind не позволяет скрыть SOAP dump."""
    if schedule.scenario.scenario not in {"spacecraft", "svlbi"}:
        return []
    return [a for a in schedule.actions if a.kind in PROPULSION_KINDS or a.parameters.get("soap", {}).get("kind") == "dump"]


def compile_events(scenario, events, *, schedule=None, prefix=False, history=False):
    """Применять только к явно названным разгрузкам; неизвестный ID не игнорируется."""
    if not isinstance(events, list):
        raise PlannerError('DUMP_FAULT_INVALID', 'Нужен список событий стабилизации')
    selected = set()
    for event in events:
        ids = event.get('dump_goal_ids') if isinstance(event, dict) else None
        if (not isinstance(event, dict) or set(event) != {'type', 'dump_goal_ids', 'policy'} or event['type'] != DUMP_FAILURE_KIND
                or not isinstance(ids, list) or not ids or any(not isinstance(k, str) or not k for k in ids)
                or len(ids) != len(set(ids)) or selected.intersection(ids)):
            raise PlannerError('DUMP_FAULT_INVALID', 'dump_long_stabilization требует уникальные dump_goal_ids без повторов между событиями')
        selected.update(ids)
        stabilization_after_dump(0., policy=event['policy'])
    if schedule is not None and not prefix:
        known = {g.name for g in schedule.goals.get_items() if g.kind == 'momentum_dump'}
        if selected - known:
            raise PlannerError('DUMP_FAULT_INVALID', 'Указана неизвестная цель разгрузки', goal_ids=sorted(selected-known))
        if not history and any(a.goal_id in selected and a.start_s < scenario.config.get('past_until_s', 0.) for a in schedule.actions):
            raise PlannerError('DUMP_FAULT_INVALID', 'Новый отказ не меняет требование уже начатой разгрузки')
    return events


def stabilization_policies(scenario):
    """Index checked requirements by goal, including goals outside the current prefix."""
    events = compile_events(scenario, scenario.config.get('dump_stabilization_failures', []), prefix=True)
    return {goal_id: event['policy'] for event in events for goal_id in event['dump_goal_ids']}
