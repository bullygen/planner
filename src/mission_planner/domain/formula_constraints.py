"""Общие обязательные формулы L2 для задач планирования.

Здесь только заданные пользователем предикаты времени/длительности/parameters.
Нет физических законов, весов или resource_core. Состояние приборов проверяют
отдельные L3/routine contracts; имя simulator_dependent не добавляет state.
"""

from dataclasses import dataclass

from mission_planner.domain.expressions import evaluate_expression, validate_expression
from mission_planner.errors import PlannerError
from mission_planner.ports.runtime_budget import check_budget


@dataclass(frozen=True)
class FormulaConstraint:
    """Предикат, его область целей и начало локальной временной оси."""
    reference: str
    source: str
    goal_ids: tuple[str, ...]
    origin_s: float = 0.


def bind_formula(raw, goal_map, *, reference, origin_s=0., sandbox=True):
    """Проверить контракт до построения native domain, в том числе при omission."""
    rule = raw.to_dict() if hasattr(raw, 'to_dict') else raw
    if not isinstance(rule, dict) or rule.get('kind') not in ('hard', 'simulator_dependent'):
        raise PlannerError('CONSTRAINT_INVALID', 'Нужно обязательное формальное правило', constraint=reference)
    if not sandbox and rule.get('approval_state') != 'released':
        raise PlannerError('CONSTRAINT_UNRELEASED', 'Production требует released', constraint=reference)
    expression = rule.get('expression')
    if (not isinstance(expression, dict) or expression.get('kind') != 'formula'
            or set(expression) - {'kind', 'source', 'goal_ids'}):
        raise PlannerError('CONSTRAINT_UNSUPPORTED', 'Для formula поддержаны source и необязательные goal_ids', constraint=reference)
    source = expression.get('source')
    validate_expression(source)
    ids = expression.get('goal_ids', list(goal_map))
    if (not isinstance(ids, list) or 'goal_ids' in expression and not ids
            or any(not isinstance(key, str) or key not in goal_map for key in ids)
            or len(set(ids)) != len(ids)):
        raise PlannerError('CONSTRAINT_INVALID', 'Нужны существующие уникальные goal_ids', constraint=reference)
    units = rule.get('units', {})
    if not isinstance(units, dict) or any(units.get(key, 's') != 's' for key in ('start', 'duration')):
        raise PlannerError('CONSTRAINT_UNITS', 'start и duration передаются в SI-секундах', constraint=reference)
    return FormulaConstraint(reference, source, tuple(goal_map[key] for key in ids), origin_s)


def formula_satisfied(rule, *, start_s, duration_s, parameters):
    """Только bool; ошибка ввода не превращается в false, неизвестный state — не ноль."""
    check_budget()
    try:
        value = evaluate_expression(rule.source, {'start': start_s - rule.origin_s,
                                                 'duration': duration_s, 'parameters': parameters})
    except (PlannerError, ArithmeticError, ValueError, TypeError, KeyError, IndexError) as error:
        raise PlannerError('CONSTRAINT_EXPRESSION_INVALID', 'Не удалось вычислить обязательную формулу',
                           constraint=rule.reference, reason=str(error)) from error
    if type(value) is not bool:
        raise PlannerError('CONSTRAINT_EXPRESSION_INVALID', 'Обязательная formula должна вернуть bool', constraint=rule.reference)
    return value


def snapshot_formulas(scenario, goals):
    """Правила snapshot: без goal_ids они применяются ко всем его действиям."""
    result, identity = [], None
    for index, raw in enumerate(scenario.config.get('constraints', [])):
        rule = raw.to_dict() if hasattr(raw, 'to_dict') else raw
        if rule.get('kind') != 'soft' and rule.get('expression', {}).get('kind') == 'formula':
            if identity is None:
                identity = {goal.name: goal.name for goal in goals}
            result.append(bind_formula(rule, identity, reference=f'config.constraints[{index}]:{rule.get("name", "")}',
                                       sandbox=scenario.sandbox))
    return result


def block_formulas(scenario, placements):
    """Все уровни дерева: поток ID без копирования actions и их больших parameters."""
    def goal_ids(node):
        for action in node.actions:
            yield action.goal_id
        for child in node.children:
            yield from goal_ids(child)
    result = []
    for placement in placements:
        def visit(node, origin, path):
            raw_rules = [(index, rule) for index, rule in enumerate(node.constraints)
                         if rule.kind != 'soft' and rule.expression.get('kind') == 'formula']
            if raw_rules:
                mapping = {}
                for key in goal_ids(node):
                    if key in mapping or key not in placement.goal_map:
                        raise PlannerError('BLOCK_CONTENT_CHANGED', 'Неполный или неоднозначный goal_map формулы', block=placement.name)
                    mapping[key] = placement.goal_map[key]
                for index, raw in raw_rules:
                    result.append(bind_formula(raw, mapping, origin_s=origin, sandbox=scenario.sandbox,
                                               reference=f'{path}.constraints[{index}]:{raw.name}'))
            for child in node.children:
                visit(child, origin + child.offset_s, path + '/' + child.name)
        visit(placement.node, placement.start_s, 'blocks/' + placement.name)
    return result


def project_snapshot_constraints(constraints, present_goal_ids):
    """После проверки полного snapshot спроецировать правила на служебный prefix.

    Hard precedence без after неприменимо; after без before должно отказать.
    Soft пары с отсутствующим участником неприменимы. Исходные dict не меняются.
    """
    result = []
    for raw in constraints:
        rule = raw.to_dict() if hasattr(raw, 'to_dict') else dict(raw)
        expression = dict(rule.get('expression', {}))
        if expression.get('kind') == 'precedence':
            if expression['after'] not in present_goal_ids:
                continue
            if rule.get('kind') == 'soft' and expression['before'] not in present_goal_ids:
                continue
        elif expression.get('kind') in ('formula', 'suitability') and 'goal_ids' in expression:
            expression['goal_ids'] = [key for key in expression['goal_ids'] if key in present_goal_ids]
            if not expression['goal_ids']:
                continue
        result.append(rule | {'expression': expression})
    return result
