"""Общие soft ConstraintSpec L2.

Пользователь задаёт безразмерную пригодность, не физический закон. Здесь нет
модели приводов, ресурсов или науки. GDS и независимый отчёт используют один
контракт; soft никогда не исключает размещение из допустимого множества.
"""

from dataclasses import dataclass
import math

from planner.domain.expressions import evaluate_expression, validate_expression
from planner.errors import PlannerError
from planner.ports.runtime_budget import check_budget


@dataclass(frozen=True)
class Preference:
    """Правило с явными глобальными ID и началом локальной оси блока."""
    reference: str
    expression: dict
    goal_ids: tuple[str, ...]
    origin_s: float = 0.
    name: str = ''


def bind_preference(raw, goal_map, *, reference, origin_s=0., sandbox=True):
    """Проверить поддерживаемое правило; неизвестное soft не игнорируется."""
    rule = raw.to_dict() if hasattr(raw, 'to_dict') else raw
    if not isinstance(rule, dict) or rule.get('kind') != 'soft':
        raise PlannerError('SOFT_CONSTRAINT_INVALID', 'Нужно правило kind=soft', constraint=reference)
    if not sandbox and rule.get('approval_state') != 'released':
        raise PlannerError('CONSTRAINT_UNRELEASED', 'Production требует released для soft', constraint=reference)
    expression = rule.get('expression')
    if not isinstance(expression, dict) or expression.get('kind') not in ('formula', 'suitability', 'precedence'):
        raise PlannerError('CONSTRAINT_UNSUPPORTED', 'Поддержаны soft formula, suitability и precedence', constraint=reference)
    kind = expression['kind']
    allowed = ({'kind', 'before', 'after', 'min_gap_s', 'max_gap_s', 'unsatisfied_suitability'} if kind == 'precedence'
               else {'kind', 'source', 'goal_ids'} | ({'unsatisfied_suitability'} if kind == 'formula' else set()))
    if set(expression) - allowed:
        raise PlannerError('SOFT_CONSTRAINT_INVALID', 'Неизвестные поля предпочтения', constraint=reference)
    units = rule.get('units', {})
    if not isinstance(units, dict) or units.get('suitability') != '1':
        raise PlannerError('SOFT_CONSTRAINT_UNITS', 'Объявите units.suitability=1', constraint=reference)
    for key, value in units.items():
        if key in ('start', 'duration', 'min_gap_s', 'max_gap_s') and value != 's':
            raise PlannerError('SOFT_CONSTRAINT_UNITS', 'Времена предпочтений задаются в SI-секундах', constraint=reference)
    if kind != 'suitability':
        penalty = expression.get('unsatisfied_suitability')
        if type(penalty) not in (int, float) or not math.isfinite(penalty) or not 0 < penalty < 1:
            raise PlannerError('SOFT_CONSTRAINT_INVALID', 'Явно задайте 0 < unsatisfied_suitability < 1', constraint=reference)
    if kind == 'precedence':
        ids = [expression.get('before'), expression.get('after')]
        if ids[0] == ids[1]:
            raise PlannerError('SOFT_CONSTRAINT_INVALID', 'Нужны две разные цели', constraint=reference)
        minimum, maximum = expression.get('min_gap_s', 0.), expression.get('max_gap_s')
        if (type(minimum) not in (int, float) or not math.isfinite(minimum) or minimum < 0
                or 'max_gap_s' in expression and (type(maximum) not in (int, float)
                    or not math.isfinite(maximum) or maximum < minimum)):
            raise PlannerError('SOFT_CONSTRAINT_INVALID', 'Неверные границы разрыва', constraint=reference)
    else:
        ids = expression.get('goal_ids')
        if not isinstance(expression.get('source'), str) or not expression['source'].strip():
            raise PlannerError('SOFT_CONSTRAINT_INVALID', 'Нужна безопасная формула source', constraint=reference)
        try:
            validate_expression(expression['source'])
        except PlannerError as error:
            raise PlannerError('SOFT_EXPRESSION_INVALID', 'Недопустимая грамматика предпочтения', constraint=reference) from error
        if not isinstance(ids, list) or not ids:
            raise PlannerError('SOFT_CONSTRAINT_INVALID', 'Явно задайте непустой список goal_ids', constraint=reference)
    if (any(not isinstance(key, str) or key not in goal_map for key in ids) or len(set(ids)) != len(ids)):
        raise PlannerError('SOFT_CONSTRAINT_INVALID', 'Неизвестные или повторные ID целей', constraint=reference)
    return Preference(reference, dict(expression), tuple(goal_map[key] for key in ids), origin_s, rule.get('name', reference))


def soft_preferences(scenario, goals, blocks=()):
    """Активные правила snapshot и каждого уровня PlanNode; ID блока переводятся явно."""
    result = []
    identity = None
    for index, raw in enumerate(scenario.config.get('constraints', [])):
        rule = raw.to_dict() if hasattr(raw, 'to_dict') else raw
        if rule.get('kind') == 'soft':
            if identity is None:
                identity = {goal.name: goal.name for goal in goals}
            result.append(bind_preference(rule, identity, reference=f'config.constraints[{index}]:{rule.get("name", "")}',
                                          sandbox=scenario.sandbox))
    def local_goal_ids(node):
        """Только ID: не клонировать действия/большие parameters ради привязки."""
        for action in node.actions:
            yield action.goal_id
        for child in node.children:
            yield from local_goal_ids(child)
    for placement in blocks:
        def visit(node, origin, path):
            rules = [(index, rule) for index, rule in enumerate(node.constraints) if rule.kind == 'soft']
            if rules:
                local = {}
                for key in local_goal_ids(node):
                    if key in local or key not in placement.goal_map:
                        raise PlannerError('BLOCK_CONTENT_CHANGED', 'Неоднозначный или неполный goal_map предпочтения', block=placement.name)
                    local[key] = placement.goal_map[key]
                for index, rule in rules:
                    result.append(bind_preference(rule, local, reference=f'{path}.constraints[{index}]:{rule.name}',
                                                  origin_s=origin, sandbox=scenario.sandbox))
            for child in node.children:
                visit(child, origin + child.offset_s, path + '/' + child.name)
        visit(placement.node, placement.start_s, 'blocks/' + placement.name)
    return result


def action_suitability(preference, *, start_s, duration_s, parameters):
    """Формула видит начало относительно своего узла, длительность в s и parameters."""
    check_budget()
    rule = preference.expression
    try:
        value = evaluate_expression(rule['source'], {'start': start_s - preference.origin_s,
                                    'duration': duration_s, 'parameters': parameters})
    except (PlannerError, ArithmeticError, ValueError, TypeError, KeyError, IndexError, SyntaxError) as error:
        raise PlannerError('SOFT_EXPRESSION_INVALID', 'Не удалось вычислить формулу предпочтения',
                           constraint=preference.reference, reason=str(error)) from error
    if rule['kind'] == 'formula':
        if type(value) is not bool:
            raise PlannerError('SOFT_EXPRESSION_INVALID', 'formula должна вернуть bool', constraint=preference.reference)
        return 1. if value else rule['unsatisfied_suitability']
    if type(value) not in (int, float) or not math.isfinite(value) or not 0 < value <= 1:
        raise PlannerError('SOFT_EXPRESSION_INVALID', 'suitability должна вернуть число в (0, 1]', constraint=preference.reference)
    return value


def pair_suitability(preference, *, before_start_s, before_duration_s, after_start_s):
    """Предпочтение разрыва применяется только при наличии обеих целей."""
    check_budget()
    rule = preference.expression
    gap = after_start_s - (before_start_s + before_duration_s)
    satisfied = gap >= rule.get('min_gap_s', 0.) and ('max_gap_s' not in rule or gap <= rule['max_gap_s'])
    return 1. if satisfied else rule['unsatisfied_suitability']


def preference_report(preferences, actions):
    """Точный отчёт по выбранным действиям, без объявления оптимальности поиска."""
    by_goal = {a.goal_id: a for a in actions}
    rows = []
    for preference in preferences:
        rule, count, penalized, loss = preference.expression, 0, 0, 0.
        if rule['kind'] == 'precedence':
            before, after = (by_goal.get(key) for key in preference.goal_ids)
            values = (() if before is None or after is None else ((after, pair_suitability(preference,
                      before_start_s=before.start_s, before_duration_s=before.duration_s, after_start_s=after.start_s)),))
            applicable = 1
        else:
            values = ((by_goal[key], action_suitability(preference, start_s=by_goal[key].start_s, duration_s=by_goal[key].duration_s,
                                         parameters=by_goal[key].parameters))
                      for key in preference.goal_ids if key in by_goal)
            applicable = len(preference.goal_ids)
        samples = []
        for action, value in values:
            samples.append({'time_s':action.start_s,'action_id':action.name,'value':value})
            count += 1
            penalized += value < 1
            loss = math.fsum((loss, -math.log(value)))
        rows.append({'constraint_ref': preference.reference, 'constraint_name': preference.name,
                     'kind': rule['kind'], 'samples':samples, 'evaluated_count': count,
                     'penalized_count': penalized, 'not_applicable_count': applicable - count,
                     'negative_log_suitability': loss, 'unit': '1'})
    return {'schema_version': 'soft-preferences-1.0', 'rules': rows,
            'negative_log_suitability': math.fsum(row['negative_log_suitability'] for row in rows),
            'unit': '1', 'includes_builtin_preferred_starts': False, 'global_optimum_proven': False}
