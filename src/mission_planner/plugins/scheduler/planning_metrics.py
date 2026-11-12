"""Все сценарии: критерии назначений и ресурсов, вычисляемые без научных данных."""

import math

from mission_planner.errors import PlannerError

METRIC_TITLES = {
    'scheduled_actions': 'Число выбранных действий',
    'scheduled_time_s': 'Суммарная длительность выбранных действий',
    'resource_time_s': 'Суммарное время ресурсов',
    'resource_count': 'Число задействованных ресурсов',
    'target_count': 'Число целей выбранных действий',
}


def schedule_metrics(schedule):
    """Выбор видов действий явный; пропуски и служебные переходы не добавляют экспозицию."""
    selection = schedule.scenario.config.get('planning_metrics')
    if selection is None:
        return {}
    if (not isinstance(selection, dict) or set(selection) != {'action_kinds'} or
            not isinstance(selection['action_kinds'], list) or not selection['action_kinds'] or
            any(not isinstance(kind, str) or not kind for kind in selection['action_kinds']) or
            len(set(selection['action_kinds'])) != len(selection['action_kinds'])):
        raise PlannerError('PLANNING_METRICS_INVALID', 'Задайте уникальные action_kinds для метрик расписания')
    actions = [action for action in schedule.actions if action.kind in selection['action_kinds']]
    for action in actions:
        if (any(type(value) not in (int, float) or not math.isfinite(value)
                for value in (action.start_s, action.duration_s)) or action.duration_s <= 0):
            raise PlannerError('PLANNING_METRICS_INVALID', 'Нужны конечные времена и положительные длительности')
    return {
        'scheduled_actions': (len(actions), '1'),
        'scheduled_time_s': (sum(action.duration_s for action in actions), 's'),
        'resource_time_s': (sum(action.duration_s * len(set(action.resources)) for action in actions), 's'),
        'resource_count': (len({resource for action in actions for resource in action.resources}), '1'),
        'target_count': (len({action.target_id for action in actions if action.target_id}), '1'),
    }
