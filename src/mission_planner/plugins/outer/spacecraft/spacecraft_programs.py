"""L1 spacecraft/svlbi: locked/critical зачтены по завершению команды L3.

Научные данные и отказ приёмника не меняют факт физического исполнения.
Незавершённые команды не дополняются запланированной длительностью.
"""

import math

from mission_planner.domain import Action
from mission_planner.errors import PlannerError
from mission_planner.plugins.scheduler.spacecraft.spacecraft_programs import labels


def summarize(execution):
    """Сохранить знаменатели/пропущенные ID; union не удваивает locked+critical."""
    schedule = execution.schedule
    goals = {g.name: g for g in schedule.goals.get_items()}
    critical = {name for name, goal in goals.items() if labels(goal)['critical']}
    expected = {a.name: a for a in schedule.actions}
    if len(expected) != len(schedule.actions):
        raise PlannerError('EXECUTION_DATA_INVALID', 'Повторные ID запланированных команд')
    locked = {a.goal_id for a in schedule.actions if a.locked and a.goal_id in goals}
    for raw in schedule.scenario.config.get('locked_actions', []):
        action = raw if isinstance(raw, Action) else Action.from_dict(raw)
        if action.goal_id in goals:
            locked.add(action.goal_id)
            # Сохранённое обязательное действие остаётся в знаменателе и при пропуске.
            expected[action.name] = action
    actual = {a.name: a for a in execution.executed_actions}
    if len(actual) != len(execution.executed_actions):
        raise PlannerError('EXECUTION_DATA_INVALID', 'Повторные ID исполненных команд')

    by_goal = {}
    for action in expected.values():
        by_goal.setdefault(action.goal_id, []).append(action)

    def completed(goal_id):
        planned = by_goal.get(goal_id, [])
        if not planned:
            return False
        for action in planned:
            result = actual.get(action.name)
            if result is None or any(getattr(result, field) != getattr(action, field)
                                     for field in ('goal_id', 'kind', 'target_id', 'parameters')):
                return False
            if not all(math.isclose(getattr(result, field), getattr(action, field), rel_tol=0, abs_tol=1e-7)
                       for field in ('start_s', 'duration_s')):
                return False
        return True

    groups = {'locked': locked, 'critical': critical, 'locked_critical': locked | critical}
    outcomes = {name: completed(name) for name in locked | critical}
    metrics, selections = {}, {}
    for key, names in groups.items():
        missed = sorted(name for name in names if not outcomes[name])
        metrics['missed_' + key + '_goals'] = len(missed)
        selections[key] = {'goal_ids': sorted(names), 'missed_goal_ids': missed, 'requested_goals': len(names)}
    return {'metrics': metrics, 'metric_units': {key: '1' for key in metrics},
            'provenance': {'scope': 'L3_command_completion', 'groups': selections}}
