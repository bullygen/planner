"""Compose user-selected actions using the same goals and constraints as L2."""

from copy import deepcopy

from planner.domain import Goals, ObservationGoal, TimeWindow
from planner.errors import PlannerError
from planner.ports.schema import finite_number


def goal_for_transition(action, *, start_s=None):
    """Автоматическое управление — проверяемая цель для общего hard checker."""
    return ObservationGoal(name=action.goal_id, kind=action.kind, target_id=action.target_id,
                           duration_s=action.duration_s, resources=action.resources,
                           windows=[TimeWindow(name="transition-window", start_s=action.start_s if start_s is None else start_s,
                                               end_s=action.get_end_s())], parameters=action.parameters)


def sequence(actions, *, name, gaps=None, approval_state='draft', evidence_refs=()):
    """Return independent goals and explicit precedence constraints for any domain.

    ``gaps`` has one record per adjacent pair: min_gap_s and optional max_gap_s.
    An omitted gap means only precedence. Setting both to zero requests adjacency.
    Resource IDs, targets, durations and physical parameters remain in each goal.
    No calibration cadence, resource choice or experiment policy is inferred.
    """
    actions = list(actions)
    if (not isinstance(name, str) or not name or not actions
            or any(not isinstance(action, ObservationGoal) for action in actions)
            or len({action.name for action in actions}) != len(actions)):
        raise PlannerError('ACTION_SEQUENCE_INVALID', 'Нужны имя и различные цели действий')
    gaps = [{} for _ in actions[1:]] if gaps is None else list(gaps)
    if len(gaps) != len(actions) - 1:
        raise PlannerError('ACTION_SEQUENCE_INVALID', 'Нужен интервал для каждой соседней пары')
    goals, constraints = Goals(name=name), []
    for action in actions:
        goals.add(action.clone())
    for before, after, gap in zip(actions, actions[1:], gaps, strict=False):
        if not isinstance(gap, dict) or set(gap) - {'min_gap_s', 'max_gap_s'}:
            raise PlannerError('ACTION_SEQUENCE_INVALID', 'Интервал задаётся min_gap_s и max_gap_s')
        minimum, maximum = gap.get('min_gap_s', 0.), gap.get('max_gap_s')
        if (not finite_number(minimum) or minimum < 0
                or maximum is not None and (not finite_number(maximum) or maximum < minimum)):
            raise PlannerError('ACTION_SEQUENCE_INVALID', 'Нужен конечный интервал 0 ≤ min ≤ max')
        constraints.append({'name': name + ':' + before.name + ':' + after.name, 'kind': 'hard',
            'approval_state': approval_state, 'owner': 'user', 'evidence_refs': list(evidence_refs),
            'expression': {'kind': 'precedence', 'before': before.name, 'after': after.name,
                           'min_gap_s': minimum, **({'max_gap_s': maximum} if maximum is not None else {})}})
    return goals, deepcopy(constraints)
