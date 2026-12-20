"""Общие hard отношения L2: разрыв в SI-секундах и привязка узлов иерархии.

Это временной контракт, одинаковый для задач планирования, без
моделей ресурсов и научных весов. Длительность не округляется отдельно от gap.
"""

import math

from planner.domain.rules.goal_references import node_goal_ids, placed_nodes, snapshot_rules
from planner.errors import PlannerError


def validate_precedence(raw, known_goals, *, sandbox=True):
    """Проверить полную декларацию до проекции на prefix или окно поиска."""
    rule = raw.to_dict() if hasattr(raw, 'to_dict') else raw
    if not isinstance(rule, dict) or not isinstance(rule.get('expression'), dict):
        raise PlannerError('PRECEDENCE_INVALID', 'Нужен объект обязательного отношения precedence')
    expression = rule.get('expression', {})
    if (rule.get('kind') not in ('hard', 'simulator_dependent') or expression.get('kind') != 'precedence'
            or set(expression) - {'kind', 'before', 'after', 'min_gap_s', 'max_gap_s'}):
        raise PlannerError('PRECEDENCE_INVALID', 'Нужен поддерживаемый обязательный контракт precedence')
    if not sandbox and rule.get('approval_state') != 'released':
        raise PlannerError('CONSTRAINT_UNRELEASED', 'Production требует released для precedence')
    before, after = expression.get('before'), expression.get('after')
    if (not isinstance(before, str) or not isinstance(after, str) or before == after
            or before not in known_goals or after not in known_goals):
        raise PlannerError('PRECEDENCE_INVALID', 'Нужны ID двух различных известных целей')
    if not valid_gap_bounds(expression):
        raise PlannerError('PRECEDENCE_INVALID', 'Нужны конечные границы 0 ≤ min_gap_s ≤ max_gap_s')
    units = rule.get('units', {})
    if not isinstance(units, dict) or any(units.get(key, 's') != 's' for key in ('min_gap_s', 'max_gap_s')):
        raise PlannerError('CONSTRAINT_UNITS', 'Границы precedence задаются в SI-секундах')
    return expression


def valid_gap_bounds(expression):
    """У обязательного и предпочтительного интервала одинаковые границы в секундах."""
    minimum, maximum = expression.get('min_gap_s', 0.), expression.get('max_gap_s')
    return (type(minimum) in (int, float) and math.isfinite(minimum) and minimum >= 0
            and ('max_gap_s' not in expression or
                 type(maximum) in (int, float) and math.isfinite(maximum) and maximum >= minimum))


def precedence_satisfied(expression, before_start_s, before_duration_s, after_start_s):
    """Считать один и тот же физический gap в native callback и checker."""
    gap = after_start_s - (before_start_s + before_duration_s)
    return gap >= expression.get('min_gap_s', 0.) and ('max_gap_s' not in expression or gap <= expression['max_gap_s'])


def snapshot_precedences(snapshot, goals):
    """Проверенные обязательные отношения snapshot, без вычисления размещений."""
    result = []
    for rule, known, _ in snapshot_rules(snapshot, goals,
            lambda r: r.get('kind') != 'soft' and r.get('expression', {}).get('kind') == 'precedence'):
        validate_precedence(rule, known, sandbox=snapshot.sandbox)
        result.append(rule)
    return result


def block_precedences(snapshot, placements):
    """Перевести local IDs каждого узла в ID плана; временные разрывы инвариантны к сдвигу."""
    result = []
    for placement, node, _, path in placed_nodes(placements):
        rules = [r for r in node.constraints if r.kind != 'soft' and r.expression.get('kind') == 'precedence']
        if not rules:
            continue
        known = set(node_goal_ids(node))
        for rule in rules:
            expression = validate_precedence(rule, known, sandbox=snapshot.sandbox)
            try:
                before, after = (placement.goal_map[expression[key]] for key in ('before', 'after'))
            except KeyError as error:
                raise PlannerError('BLOCK_CONTENT_CHANGED', 'В goal_map нет цели precedence', block=placement.name) from error
            result.append(rule.to_dict() | {'name': path + ':' + rule.name,
                'expression': expression | {'before': before, 'after': after}})
    return result
