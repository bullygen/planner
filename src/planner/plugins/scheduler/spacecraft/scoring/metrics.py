"""L2 spacecraft/svlbi: измерения §22 из исполненного плана и настоящего L3.

Сумма положительных приращений |h|, квоты классов и запас перед locked имеют
семантику, заданную владельцем проекта. Нет суррогатных ресурсных формул.
Результат содержит только скаляры; исходные массивы телеметрии не копируются.
"""

import math

from planner.errors import PlannerError
from planner.physics.data_transport.coverage import intersection, union
from planner.plugins.outer.spacecraft.spacecraft_metrics import wheel_statistics
from planner.physics.units import metric_converter
from planner.plugins.scheduler.spacecraft.program.labels import observation_goals
from planner.plugins.scheduler.spacecraft.scoring.contract import METRICS
from planner.plugins.scheduler.spacecraft.scoring.contract import mode_value


def intervals(actions):
    """Непересекающееся объединение интервалов; параллельные команды не удваивают время."""
    return union((action.start_s, action.get_end_s()) for action in actions)


def summarize(execution, goals, policy, *, origin_s=0., locked_actions=()):
    """Оценить выполненный вариант относительно полного набора запрошенных целей.

    Частичный вариант допустим как условная проба GDS, но пропущенные цели
    остаются в знаменателях квот/приоритетов. Неуспешный L3 не получает нулевой
    расход или положительные margins. L4 научная ценность здесь не вычисляется.
    """
    values = {key: None for key in METRICS}
    units = {key: spec[0] for key, spec in METRICS.items()}
    for kind in policy['class_targets']:
        key = f'class_completion_deficit:{kind}'
        values[key], units[key] = None, '1'
    report = {'metrics': values, 'metric_units': units, 'scope': 'successful_L3_conditional_schedule'}
    if not execution.success:
        return report
    actions = execution.schedule.actions
    selected = {rule['metric'] for rule in policy['rules']}
    for name in ('total_slew_time_s', 'dump_count', 'minimum_battery_reserve_margin_ah', 'minimum_memory_free_bytes'):
        if name in selected and execution.metrics.get(name) is not None:
            values[name] = metric_converter(execution.metric_units.get(name), units[name], field=name)(execution.metrics[name])
    if 'wheel_momentum_growth_nms' in selected:
        _, values['wheel_momentum_growth_nms'] = wheel_statistics(execution)
    observations = sorted((a for a in actions if a.parameters.get('produces_observations')),
                          key=lambda item: (item.start_s, item.name))
    by_goal = {a.goal_id: a for a in observations}
    if len(by_goal) != len(observations):
        raise PlannerError('PREFERENCE_ACTION_DUPLICATE', 'Вариант содержит повторную цель наблюдений')
    requested = observation_goals(goals)
    fractions = {key: min(1., by_goal[key].duration_s / goal.duration_s) if key in by_goal else 0.
                 for key, goal in requested.items()}
    values['missed_observation_priority'] = math.fsum(goal.priority * (1. - fractions[key]) for key, goal in requested.items())
    for kind, target in policy['class_targets'].items():
        members = [key for key, goal in requested.items() if goal.kind == kind]
        values[f'class_completion_deficit:{kind}'] = max(0., target - math.fsum(fractions[key] for key in members) / len(members))
    downlink = intervals(a for a in actions if a.kind.startswith('downlink'))
    busy = intervals(a for a in actions if not a.kind.startswith('downlink') and not a.parameters.get('generated_idle_hold'))
    total = 0.
    for begin, end in intersection(downlink, busy):
        total += end - begin
    values['downlink_busy_time_s'] = total
    if policy['programs']:
        fragments = 0
        for program in policy['programs'].values():
            group = intervals(a for a in observations if a.goal_id in program['goal_ids'])
            fragments += sum(right[0] - left[1] > program['maximum_gap_s'] for left, right in zip(group, group[1:]))
        values['program_fragmentation'] = fragments
    if policy['mode_paths']:
        signatures = [tuple(mode_value(a.parameters, path) for path in policy['mode_paths']) for a in observations]
        values['instrument_mode_switches'] = sum(left != right for left, right in zip(signatures, signatures[1:]))
    locked_ids = {saved['goal_id'] for saved in locked_actions if saved['start_s'] >= origin_s}
    locked = [a for a in actions if a.goal_id in locked_ids or a.locked and a.start_s >= origin_s]
    if locked_ids <= {a.goal_id for a in locked} and locked:
        slack = []
        for action in locked:
            incoming = [a for a in actions if a.parameters.get('generated_transition') and a.parameters.get('transition_to') == action.goal_id]
            # Запас после предшествующей команды корпуса и обязательного slew.
            previous_end = max((a.get_end_s() for a in actions if 'spacecraft' in a.resources
                and a not in incoming and a is not action and not a.parameters.get('generated_idle_hold')
                and a.get_end_s() <= action.start_s), default=origin_s)
            slack.append(action.start_s - previous_end - math.fsum(a.duration_s for a in incoming))
        values['minimum_locked_slack_s'] = min(slack)
    return report
