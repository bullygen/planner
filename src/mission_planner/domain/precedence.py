"""Общие hard отношения L2: разрыв в SI-секундах и привязка узлов иерархии.

Это временной контракт, одинаковый для задач планирования, без
моделей ресурсов и научных весов. Длительность не округляется отдельно от gap.
"""

import math

from mission_planner.errors import PlannerError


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
    minimum, maximum = expression.get('min_gap_s', 0.), expression.get('max_gap_s')
    if (type(minimum) not in (int, float) or not math.isfinite(minimum) or minimum < 0
            or 'max_gap_s' in expression and (type(maximum) not in (int, float)
                or not math.isfinite(maximum) or maximum < minimum)):
        raise PlannerError('PRECEDENCE_INVALID', 'Нужны конечные границы 0 ≤ min_gap_s ≤ max_gap_s')
    units = rule.get('units', {})
    if not isinstance(units, dict) or any(units.get(key, 's') != 's' for key in ('min_gap_s', 'max_gap_s')):
        raise PlannerError('CONSTRAINT_UNITS', 'Границы precedence задаются в SI-секундах')
    return expression


def precedence_satisfied(expression, before_start_s, before_duration_s, after_start_s):
    """Считать один и тот же физический gap в native callback и checker."""
    gap = after_start_s - (before_start_s + before_duration_s)
    return gap >= expression.get('min_gap_s', 0.) and ('max_gap_s' not in expression or gap <= expression['max_gap_s'])


def snapshot_precedences(scenario, goals):
    """Проверенные обязательные отношения snapshot, без вычисления размещений."""
    result, known = [], None
    for raw in scenario.config.get('constraints', []):
        rule = raw.to_dict() if hasattr(raw, 'to_dict') else raw
        if rule.get('kind') != 'soft' and rule.get('expression', {}).get('kind') == 'precedence':
            if known is None:
                known = {goal.name for goal in goals}
            validate_precedence(rule, known, sandbox=scenario.sandbox)
            result.append(rule)
    return result


def block_precedences(scenario, placements):
    """Перевести local IDs каждого узла в ID плана; временные разрывы инвариантны к сдвигу."""
    def ids(node):
        for action in node.actions:
            yield action.goal_id
        for child in node.children:
            yield from ids(child)
    result = []
    for placement in placements:
        def visit(node, path):
            rules = [r for r in node.constraints if r.kind != 'soft' and r.expression.get('kind') == 'precedence']
            if rules:
                known = set(ids(node))
                for rule in rules:
                    expression = validate_precedence(rule, known, sandbox=scenario.sandbox)
                    try:
                        before, after = (placement.goal_map[expression[key]] for key in ('before', 'after'))
                    except KeyError as error:
                        raise PlannerError('BLOCK_CONTENT_CHANGED', 'В goal_map нет цели precedence', block=placement.name) from error
                    result.append(rule.to_dict() | {'name': path + ':' + rule.name,
                        'expression': expression | {'before': before, 'after': after}})
            for child in node.children:
                visit(child, path + '/' + child.name)
        visit(placement.node, 'blocks/' + placement.name)
    return result
