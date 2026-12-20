"""L2 spacecraft/svlbi: одна линия корпуса и независимые бортовые действия.

Физика и именование приборов не попадают в общий resource contract/GDS.
Вспомогательное действие использует фактическую ориентацию из SOAP trace.
"""

from planner.errors import PlannerError


def auxiliary(action):
    return 'spacecraft' not in action.resources and action.parameters.get('soap', {}).get('kind') == 'none'


def validate_auxiliary(action):
    if not auxiliary(action) or any(action.parameters.get(key) for key in
            ('produces_observations', 'requires_pointing', 'pointing_at_end', 'target_quaternion_wxyz', 'attitude_trajectory')):
        raise PlannerError('AUXILIARY_CONTROL_INVALID', 'Параллельное бортовое действие не командует ориентацией корпуса')


def validate_lanes(actions):
    auxiliaries = set()
    for index, action in enumerate(actions):
        if auxiliary(action):
            validate_auxiliary(action)
            auxiliaries.add(index)
        elif 'spacecraft' not in action.resources:
            raise PlannerError('BODY_CONTROL_RESOURCE_REQUIRED', 'Команда корпуса требует ресурса spacecraft')
    return auxiliaries


def install_context(problem, goals, *, origin_s, quantum_s):
    """Детерминированный полный placement, включая пропуски и partial assignment."""
    def context(placements):
        records = sorted((p.action, origin_s + p.start * quantum_s, goals[p.action].duration_s)
                         for p in placements if not p.omitted)
        return [float(v) for record in records for v in record]
    problem.set_duration_context_provider(context, 'spacecraft-placement-v1')


def install_duplicate_streams(problem, goals):
    """Копии одного потока начинаются вместе; optional отсутствующий канал допустим."""
    from itertools import combinations
    from planner.plugins.twin.spacecraft.radio.downlink import duplicate_groups
    indices = {goal.name: i for i, goal in enumerate(goals)}
    for group in duplicate_groups(goals, placed=False).values():
        for first, second in combinations(group, 2):
            problem.add_pair_suitability(indices[first.name], indices[second.name], lambda a, b: float(a.start == b.start))
