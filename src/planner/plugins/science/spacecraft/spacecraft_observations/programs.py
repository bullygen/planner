"""L4 spacecraft/svlbi: доли научных программ для L1 §23.

Доли поступают из соответствующего L4. Они не являются качеством изображения,
информацией Фишера или вероятностью успешного исполнения.
"""

import math

from planner.errors import PlannerError
from planner.plugins.science.spacecraft.coverage import masks
from planner.plugins.scheduler.spacecraft.program.labels import labels
from planner.ports.schema import finite_number

METRICS = ('high_priority_completion_fraction', 'mandatory_high_priority_completion_fraction',
           'missed_high_priority_goals', 'missed_mandatory_high_priority_goals')


def request(goals):
    """Сохранять полный знаменатель, включая неразмещённые optional цели."""
    return [{'goal_id': g.name, 'optional': g.optional, 'high_priority': labels(g)['high_priority']}
            for g in goals]


def completion(goal, exposure):
    fraction = min(1., exposure / goal.duration_s)
    return fraction if fraction == 1 or goal.parameters.get('partial_science_allowed', False) else 0.


def exposure_completion(schedule, goals, intervals):
    """Использовать уже вычисленные L4 интервалы всех требуемых полос."""
    goals = list(goals)
    actions = {a.goal_id: a for a in schedule.actions}
    fractions = {}
    for goal in goals:
        action = actions.get(goal.name)
        fractions[goal.name] = completion(goal, masks.duration(intervals.get(action.name, []))) if action else 0.
    return {'goals': request(goals), 'fractions': fractions}


def summarize(goals, fractions):
    """Дедупликация объединения категорий; пустая доля неизвестна, счётчик нулевой."""
    ids = [g['goal_id'] for g in goals]
    if len(set(ids)) != len(ids) or set(fractions) != set(ids):
        raise PlannerError('SCIENCE_DATA_INVALID', 'Доли программы должны соответствовать всем уникальным запрошенным целям')
    if any(not finite_number(v) or not 0 <= v <= 1 for v in fractions.values()):
        raise PlannerError('SCIENCE_DATA_INVALID', 'Доля программы должна быть конечной в [0,1]')
    for goal in goals:
        if type(goal.get('optional')) is not bool or type(goal.get('high_priority', False)) is not bool:
            raise PlannerError('PROGRAM_CATEGORY_INVALID', 'Категории научной программы должны быть boolean')
    mandatory = {g['goal_id'] for g in goals if not g['optional']}
    high = {g['goal_id'] for g in goals if g.get('high_priority', False)}
    groups = {'high_priority': high, 'mandatory_high_priority': mandatory | high}
    metrics, selections = {}, {}
    for key, names in groups.items():
        metrics[key + '_completion_fraction'] = math.fsum(fractions[name] for name in names) / len(names) if names else None
        metrics['missed_' + key + '_goals'] = sum(fractions[name] < 1 for name in names)
        selections[key] = {'goal_ids': sorted(names), 'requested_goals': len(names)}
    return {'metrics': metrics, 'metric_units': {key: '1' for key in metrics},
            'provenance': {'scope': 'L4_program_completion', 'goals': goals, 'fractions': dict(fractions), 'groups': selections}}


def attach(result, payload):
    """Старый dataset без полного знаменателя не получает выдуманных долей."""
    if payload is not None:
        report = summarize(payload['goals'], payload['fractions'])
        result.metrics.update(report['metrics'])
        result.metric_units.update(report['metric_units'])
        result.provenance['program_completion'] = report['provenance']
    return result
