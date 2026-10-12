"""Spacecraft §4: группы ссылок на общие ConstraintSpec, исполняемые L2.

Никакой второй грамматики: formula/suitability/precedence принадлежат общему
контракту планирования. Группы лишь связывают их с назначением наблюдения.
"""

from mission_planner.errors import PlannerError

GROUPS = ('env', 'spacecraft', 'science', 'obs_other', 'urgency', 'other')


def predicate_groups(value):
    """Имена групп фиксированы сценарием; каждый элемент — имя ConstraintSpec."""
    if not isinstance(value, dict) or set(value) - set(GROUPS):
        raise PlannerError('OBSERVATION_PREDICATES_INVALID', 'Неизвестная группа предикатов наблюдения')
    result = {}
    for group, names in value.items():
        if (not isinstance(names, list) or any(not isinstance(name, str) or not name for name in names)
                or len(set(names)) != len(names)):
            raise PlannerError('OBSERVATION_PREDICATES_INVALID', 'Укажите уникальные имена ConstraintSpec', group=group)
        result[group] = list(names)
    return result


def retain_predicate_context(scenario, goals):
    """Сохранить определения групп перед ограничением причинного prefix.

    Только словарь имён целей и используемые группами правила: без будущих
    массивов параметров, планов или копии полного ExperimentIntent.
    """
    if scenario.scenario != 'spacecraft' or 'observation_predicate_context' in scenario.config:
        return
    from copy import deepcopy
    names = {name for goal in goals for refs in predicate_groups(goal.parameters.get('predicates', {})).values() for name in refs}
    if names:
        scenario.config['observation_predicate_context'] = {
            'goal_ids': [goal.name for goal in goals],
            'constraints': [deepcopy(rule) for rule in scenario.config.get('constraints', []) if rule.get('name') in names]}


def _context_rules(scenario, goals):
    """Исходная привязка групп не разрешает удалять актуальные L2 правила."""
    current = scenario.config.get('constraints', [])
    context = scenario.config.get('observation_predicate_context')
    if context is None:
        return current, {goal.name: goal.name for goal in goals}
    if (not isinstance(context, dict) or set(context) != {'goal_ids', 'constraints'}
            or not isinstance(context['goal_ids'], list) or not isinstance(context['constraints'], list)
            or any(not isinstance(key, str) or not key for key in context['goal_ids'])
            or len(set(context['goal_ids'])) != len(context['goal_ids'])
            or any(not isinstance(rule, dict) or not isinstance(rule.get('name'), str) for rule in context['constraints'])):
        raise PlannerError('OBSERVATION_PREDICATE_CONTEXT_INVALID', 'Повреждён исходный контекст предикатов')
    from mission_planner.domain.formula_constraints import project_snapshot_constraints
    names = {rule['name'] for rule in context['constraints']}
    present = {goal.name for goal in goals}
    try:
        projected = project_snapshot_constraints(context['constraints'], present)
    except (KeyError, TypeError, AttributeError) as error:
        raise PlannerError('OBSERVATION_PREDICATE_CONTEXT_INVALID', 'Неполное определение исходного предиката') from error
    # Сравниваются списки с кратностью, а не множества: дубликат не теряется.
    actual = [rule for rule in current if rule.get('name') in names]
    unmatched = list(actual)
    for rule in projected:
        if rule not in unmatched:
            raise PlannerError('OBSERVATION_PREDICATE_CONTEXT_INVALID', 'Применимое правило не совпадает с исходным контекстом', constraint=rule['name'])
        unmatched.remove(rule)
    if unmatched:
        raise PlannerError('OBSERVATION_PREDICATE_CONTEXT_INVALID', 'Неоднозначная или неактуальная проекция предикатов')
    mapping = {key: key for key in context['goal_ids']}
    mapping.update({goal.name: goal.name for goal in goals})
    return context['constraints'] + [rule for rule in current if rule.get('name') not in names], mapping


def validate_predicate_bindings(scenario, goals, blocks=()):
    """Проверить область ссылок до native allocation и после ручного редактирования.

    Один и тот же шаблон блока можно вставить несколько раз: его local goal IDs
    разрешаются через goal_map соответствующего placement. Одинаковые имена
    правил в независимых блоках не конфликтуют, если относятся к разным целям.
    """
    requested = {goal.name: predicate_groups(goal.parameters.get('predicates', {})) for goal in goals}
    if not any(any(names for names in groups.values()) for groups in requested.values()):
        return
    from mission_planner.domain.formula_constraints import bind_formula
    from mission_planner.domain.preferences import bind_preference
    from mission_planner.domain.precedence import validate_precedence

    wanted = {name for groups in requested.values() for names in groups.values() for name in names}
    resolved = {}

    def collect(rules, mapping, path):
        for raw in rules:
            rule = raw.to_dict() if hasattr(raw, 'to_dict') else raw
            if rule.get('name') not in wanted:
                continue
            reference = path + ':' + rule['name']
            expression = rule.get('expression', {})
            if rule.get('kind') == 'soft':
                targets = bind_preference(rule, mapping, reference=reference, sandbox=scenario.sandbox).goal_ids
            elif expression.get('kind') == 'formula':
                targets = bind_formula(rule, mapping, reference=reference, sandbox=scenario.sandbox).goal_ids
            elif expression.get('kind') == 'precedence':
                spec = validate_precedence(rule, set(mapping), sandbox=scenario.sandbox)
                targets = (mapping[spec['before']], mapping[spec['after']])
            else:
                raise PlannerError('OBSERVATION_PREDICATE_UNSUPPORTED',
                    'Предикат должен быть formula, suitability или precedence', constraint=reference)
            for target in targets:
                resolved.setdefault((target, rule['name']), []).append(reference)

    rules, mapping = _context_rules(scenario, goals)
    collect(rules, mapping, 'config.constraints')

    def local_ids(node):
        for action in node.actions:
            yield action.goal_id
        for child in node.children:
            yield from local_ids(child)

    for placement in blocks:
        def visit(node, path):
            if node.constraints:
                try:
                    mapping = {key: placement.goal_map[key] for key in local_ids(node)}
                except KeyError as error:
                    raise PlannerError('BLOCK_CONTENT_CHANGED', 'Неполный goal_map предиката', block=placement.name) from error
                collect(node.constraints, mapping, path)
            for child in node.children:
                visit(child, path + '/' + child.name)
        visit(placement.node, 'blocks/' + placement.name)
    for goal, groups in requested.items():
        for group, names in groups.items():
            for name in names:
                matches = resolved.get((goal, name), [])
                if len(matches) != 1:
                    raise PlannerError('OBSERVATION_PREDICATE_UNBOUND' if not matches else 'OBSERVATION_PREDICATE_AMBIGUOUS',
                        'Нужен ровно один ConstraintSpec с этим именем в области цели', goal=goal, group=group, constraint=name)
