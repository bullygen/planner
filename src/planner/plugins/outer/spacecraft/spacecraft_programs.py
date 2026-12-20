"""L1 spacecraft/svlbi: locked/critical зачтены по завершению команды L3.

Научные данные и отказ приёмника не меняют факт физического исполнения.
Незавершённые команды не дополняются запланированной длительностью.
"""

import math

from planner.domain import Action
from planner.errors import PlannerError
from planner.plugins.scheduler.spacecraft.program.labels import labels


def _commands(actions, source):
    commands = {action.name: action for action in actions}
    if len(commands) != len(actions):
        raise PlannerError('EXECUTION_DATA_INVALID', f'Повторные ID {source} команд')
    return commands


def summarize(execution):
    """Сохранить знаменатели/пропущенные ID; union не удваивает locked+critical."""
    schedule = execution.schedule
    goals = schedule.goals.get_all()
    critical = {name for name, goal in goals.items() if labels(goal)['critical']}
    expected = _commands(schedule.actions, 'запланированных')
    locked = {a.goal_id for a in schedule.actions if a.locked and a.goal_id in goals}
    for raw in schedule.snapshot.config.get('locked_actions', []):
        action = raw if isinstance(raw, Action) else Action.from_dict(raw)
        if action.goal_id in goals:
            locked.add(action.goal_id)
            # Сохранённое обязательное действие остаётся в знаменателе и при пропуске.
            expected[action.name] = action
    actual = _commands(execution.executed_actions, 'исполненных')
    tracked = locked | critical
    missing = tracked - {a.goal_id for a in expected.values()}
    for action in expected.values():
        if action.goal_id not in tracked or action.goal_id in missing:
            continue
        result = actual.get(action.name)
        if (result is None or any(getattr(result, field) != getattr(action, field)
                                  for field in ('goal_id', 'kind', 'target_id', 'parameters'))
                or not all(math.isclose(getattr(result, field), getattr(action, field), rel_tol=0, abs_tol=1e-7)
                           for field in ('start_s', 'duration_s'))):
            missing.add(action.goal_id)
    metrics, selections = {}, {}
    for key, names in (('locked', locked), ('critical', critical), ('locked_critical', tracked)):
        missed = sorted(names & missing)
        metrics['missed_' + key + '_goals'] = len(missed)
        selections[key] = {'goal_ids': sorted(names), 'missed_goal_ids': missed, 'requested_goals': len(names)}
    return {'metrics': metrics, 'metric_units': {key: '1' for key in metrics},
            'provenance': {'scope': 'L3_command_completion', 'groups': selections}}
