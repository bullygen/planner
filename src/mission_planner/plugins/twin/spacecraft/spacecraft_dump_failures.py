"""An explicit changed recovery requirement; native propulsion is still measured by SOAP."""

import math

from mission_planner.domain import DynamicConstraintFeedback
from mission_planner.errors import PlannerError
from mission_planner.plugins.scheduler.spacecraft.propulsion_actions import stabilization_after_dump

KIND = 'dump_long_stabilization'


def compile_events(scenario, events, *, schedule=None, prefix=False, history=False):
    """Применять только к явно названным разгрузкам; неизвестный ID не игнорируется."""
    if not isinstance(events, list):
        raise PlannerError('DUMP_FAULT_INVALID', 'Нужен список событий стабилизации')
    selected = set()
    for event in events:
        ids = event.get('dump_goal_ids') if isinstance(event, dict) else None
        if (not isinstance(event, dict) or set(event) != {'type', 'dump_goal_ids', 'policy'} or event['type'] != KIND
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


def selected_goals(scenario):
    """Prefix может ещё не содержать будущую цель; полный набор проверяется до L3."""
    events = compile_events(scenario, scenario.config.get('dump_stabilization_failures', []), prefix=True)
    return {key for event in events for key in event['dump_goal_ids']}


def effective_policy(schedule, dump):
    """Отдельная реализация требования, без изменения параметров исходной команды."""
    for event in compile_events(schedule.scenario, schedule.scenario.config.get('dump_stabilization_failures', []), prefix=True):
        if getattr(dump, 'goal_id', dump.name) in event['dump_goal_ids']:
            return event['policy']
    return dump.parameters['stabilization_policy']


def repair_feedback(schedule):
    """Точное входное правило проекта уже известно до нового причинного прогона."""
    selected, durations = selected_goals(schedule.scenario), {}
    quantum = schedule.scenario.time_quantum_s
    # Тот же допуск сетки, что при переводе измерений в dump_feedback.
    for goal in schedule.goals.get_items():
        if goal.name in selected:
            required = math.ceil((stabilization_after_dump(0., policy=effective_policy(schedule, goal)) - 1e-8) / quantum) * quantum
            durations[goal.parameters['stabilization_goal_id']] = required
    return DynamicConstraintFeedback(name='dump-stabilization-requirement', realized_durations=durations)
