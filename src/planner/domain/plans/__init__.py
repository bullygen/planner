"""Версионирование планов, иерархические блоки и безопасная ручная правка."""

from copy import deepcopy

from planner.domain.models import Action, BlockContract, BlockPlacement, ExperimentIntent, Goals, ObservationGoal, PlanNode, ScheduleCandidate, TimeWindow
from planner.domain.hierarchy import flatten_node, node_hash, protected_action_paths, validate_placement
from planner.domain.rules.goal_references import rebind_goal_parameters
from planner.domain.simulation.routines import (block_routine_definitions, merge_routine_definitions,
    require_same_routine, routine_definitions_for, validate_routine_bindings)
from planner.errors import PlannerError
from planner.domain.content import digest


def schedule_hash(schedule: ScheduleCandidate) -> str:
    """Содержание без статуса проверки: контекст, цели и фактические действия."""
    from planner.domain.content import content_identity
    scenario = content_identity(schedule.scenario.to_dict())
    return digest({"scenario": scenario, "goals": schedule.goals.to_dict(),
                   "actions": [a.to_dict() for a in schedule.actions],
                   "blocks": [b.to_dict() for b in schedule.blocks]})


def invalidate(schedule, *, name, parent):
    """Любое изменение плана требует нового causal forward pass, включая L3."""
    schedule.set({"name": name, "status": "DRAFT", "checked_hash": None, "parent_ref": parent,
                  "violations": [], "state_trace": [], "diagnostics": {},
                  "payload_refs": {k: v for k, v in schedule.payload_refs.items() if k != "state_trace"}})
    return schedule


def require_checked(schedule: ScheduleCandidate):
    """Не разрешать downstream после ручного изменения или устаревшей проверки."""
    if schedule.status != "FEASIBLE" or schedule.checked_hash != schedule_hash(schedule):
        raise PlannerError("PLAN_RECHECK_REQUIRED", "Расписание нужно повторно проверить на ограничения")
    from planner.domain.preferences import soft_preferences
    goals = schedule.goals.get_all().values()
    if (soft_preferences(schedule.scenario, goals, schedule.blocks)
            and schedule.diagnostics.get('soft_constraints', {}).get('schema_version') != 'soft-preferences-1.0'):
        raise PlannerError("PLAN_RECHECK_REQUIRED", "Для soft constraints отсутствует отчёт текущего контракта; повторите проверку")
    from planner.domain.formula_constraints import snapshot_formulas, block_formulas
    if ((snapshot_formulas(schedule.scenario, goals) or block_formulas(schedule.scenario, schedule.blocks))
            and schedule.diagnostics.get('formula_constraints', {}).get('schema_version') != 'hard-formulas-1.0'):
        raise PlannerError("PLAN_RECHECK_REQUIRED", "Обязательные формулы нужно проверить по текущему контракту")
    from planner.domain.precedence import snapshot_precedences, block_precedences
    if ((snapshot_precedences(schedule.scenario, goals) or block_precedences(schedule.scenario, schedule.blocks))
            and schedule.diagnostics.get('precedence_constraints', {}).get('schema_version') != 'hard-precedence-1.0'):
        raise PlannerError("PLAN_RECHECK_REQUIRED", "Предшествование нужно проверить по текущему контракту SI-секунд")


def schedule_approximation(schedule):
    """Только исходные размещения для поиска: без старой телеметрии и сертификатов.

    Отдельные снимки полей не создают alias между деревьями MSB. Доступ
    к вынесенной state_trace не требуется: GDS читает только actions.
    """
    return ScheduleCandidate(name=schedule.name, scenario=schedule.scenario.clone(),
        goals=schedule.goals.clone(), actions=[a.clone() for a in schedule.actions],
        blocks=[p.clone() for p in schedule.blocks],
        provenance={key: deepcopy(schedule.provenance[key]) for key in
                    ('system_generated_goals', 'system_generated_constraints') if key in schedule.provenance})


def intent_from_schedule(schedule, *, name, seed=None):
    """Подготовить независимую задачу L1 из плана, сохранив его goals/blocks/locks."""
    return ExperimentIntent(name=name, scenario=schedule.scenario.clone(), goals=schedule.goals.clone(),
        blocks=[p.clone() for p in schedule.blocks], initial_schedule=schedule_approximation(schedule),
        decisions=deepcopy(schedule.repaired_decisions), seed=schedule.scenario.seed if seed is None else seed,
        provenance={'parent_schedule': schedule.name, 'purpose': 'optimization_input',
                    **{key: deepcopy(schedule.provenance[key]) for key in
                       ('system_generated_goals', 'system_generated_constraints') if key in schedule.provenance}})


def clone_search_intent(intent):
    """Копия кандидата не размножает traces исходного приближения по популяции."""
    if intent.initial_schedule is None:
        return intent.clone()
    lean = type(intent)(**(intent.get() | {'initial_schedule': schedule_approximation(intent.initial_schedule)}))
    return lean.clone()


def validate_calendar_changes(name, changes):
    from math import isfinite
    if not isinstance(name, str) or not name.strip() or len(name) > 200 or not isinstance(changes, list) or len(changes) > 10000:
        raise PlannerError('INPUT_INVALID', 'Укажите название расписания и до 10 000 календарных правок')
    seen = set()
    for change in changes:
        if (not isinstance(change, dict) or set(change) - {'insert'} != {'action_id', 'patch'}
                or not isinstance(change['action_id'], str) or change['action_id'] in seen or not isinstance(change['patch'], dict)
                or not change['patch'] or set(change['patch']) - {'start_s', 'duration_s', 'locked'}
                or ('locked' in change['patch'] and change['patch']['locked'] is not True)
                or not all(type(v) in (float, int) and abs(v) <= 1.7976931348623157e308 and isfinite(v) for k, v in change['patch'].items() if k != 'locked')
                or change['patch'].get('duration_s', 1) <= 0):
            raise PlannerError('INPUT_INVALID', 'Правка содержит ID, начало или положительную длительность в секундах')
        seen.add(change['action_id'])
        if 'insert' in change:
            slot = change['insert']
            if (not isinstance(slot, dict) or set(slot) != {'goal_id'} or not isinstance(slot['goal_id'], str)
                    or not change['action_id'].strip() or len(change['action_id']) > 200 or 'start_s' not in change['patch']):
                raise PlannerError('INPUT_INVALID', 'Укажите цель, имя нового действия и начальное время')


def repeat_constraints(rules, source, target, predicates):
    """Extend per-goal rules, preserving each original precedence pair."""
    for index, rule in enumerate(list(rules)):
        if hasattr(rule, 'to_dict'):
            rules[index] = rule = rule.to_dict()
        expression = rule['expression']
        if source in expression.get('goal_ids', []):
            expression['goal_ids'].append(target)
        if expression['kind'] != 'precedence' or source not in (expression['before'], expression['after']):
            continue
        copy = deepcopy(rule)
        copy['name'] = f"{rule.get('name', index)} ({target})"
        copy['expression']['before' if expression['before'] == source else 'after'] = target
        rules.append(copy)
        for names in predicates.values():
            if rule.get('name') in names:
                names[names.index(rule['name'])] = copy['name']


def protected_actions(schedule):
    config = schedule.scenario.config
    fixed = config.get('locked_actions', [])
    locked = {row.get('name') for row in fixed}
    goals = {row.get('goal_id') for row in fixed}
    return locked | {a.name for a in schedule.actions if a.locked or a.goal_id in goals
                     or a.start_s < config.get('past_until_s', 0.)}


def available_goals(schedule):
    """Offer unplaced goals and ordinary scientific scans that can be repeated independently."""
    if 'system_program' in schedule.scenario.provenance or 'system_program' in schedule.provenance:
        return {}
    config = schedule.scenario.config
    occupied = {a.goal_id for a in schedule.actions}
    protected = {key for block in schedule.blocks for key in block.goal_map.values()}
    protected.update(row.get('goal_id') for row in config.get('locked_actions', []))
    locked = protected_actions(schedule)
    protected.update(a.goal_id for a in schedule.actions if a.name in locked or a.block_id is not None
                     or a.parameters.get('generated_transition') or a.parameters.get('generated_idle_hold'))
    for rule in config.get('constraints', []):
        expression = (rule.to_dict() if hasattr(rule, 'to_dict') else rule)['expression']
        if expression['kind'] not in ('formula', 'suitability', 'precedence', 'antenna_visit'):
            protected.update(occupied.intersection(expression.get('goal_ids', occupied)))
    return {g.name: g for g in schedule.goals.get_items() if g.name not in protected
            and not g.parameters.get('generated_transition') and not g.parameters.get('generated_idle_hold')
            and (g.name not in occupied or g.kind == 'science_scan')}


def edit_schedule(schedule: ScheduleCandidate, changes: list[dict], *, name: str) -> ScheduleCandidate:
    """Создать новую версию; locked/past нельзя изменять даже через JSON редактор."""
    edited = schedule.clone()
    by_id = {action.name: action for action in edited.actions}
    past = schedule.scenario.config.get("past_until_s", 0.0)
    locked = protected_actions(schedule)
    available = {}
    if any('insert' in c for c in changes):
        validate_calendar_changes(name, changes)
        available = available_goals(edited)
        occupied = {a.goal_id for a in edited.actions}
    for change in changes:
        action = by_id.get(change["action_id"])
        patch = change["patch"]
        if 'insert' in change:
            goal = available.get(change['insert']['goal_id'])
            key = change['action_id']
            if action is not None or not goal or (key in edited.goals.items and key != goal.name):
                raise PlannerError('INPUT_INVALID', 'Выберите доступную цель и новое имя действия')
            if patch['start_s'] < past or key in locked:
                raise PlannerError('LOCKED_PLAN', 'Прошедшее время закрыто для вставки')
            if goal.name in occupied:
                if key == goal.name:
                    raise PlannerError('INPUT_INVALID', 'Повторному наблюдению нужно новое имя')
                source = goal.name
                goal = goal.clone()
                goal.name = key
                goal.parameters = rebind_goal_parameters(goal.parameters, {source:key}, edited.scenario)
                repeat_constraints(edited.scenario.config.get('constraints', []), source, key,
                                   goal.parameters.get('predicates', {}))
                edited.goals.add(goal)
            else:
                del available[goal.name]
            action = Action(name=change['action_id'], goal_id=goal.name, target_id=goal.target_id, kind=goal.kind,
                            resources=goal.resources, parameters=deepcopy(goal.parameters), start_s=patch['start_s'],
                            duration_s=patch.get('duration_s', goal.duration_s), locked=patch.get('locked', False))
            by_id[action.name] = action
            continue
        if action is None:
            raise PlannerError("ACTION_NOT_FOUND", "Действие не найдено")
        if action.name in locked:
            raise PlannerError("LOCKED_PLAN", "Зафиксированное действие или прошлое менять нельзя")
        allowed = {"start_s", "duration_s", "target_id", "resources", "parameters", "kind"}
        if patch.get('locked') is True:
            allowed.add('locked')
        if set(patch) - allowed:
            raise PlannerError("EDIT_FIELD_FORBIDDEN", "Это поле не редактируется вручную")
        # Сначала построение полного кандидата, затем замена — много полей атомарны.
        payload = action.to_dict() | deepcopy(patch)
        if payload["start_s"] < past:
            raise PlannerError("LOCKED_PLAN", "Будущее действие нельзя перенести в зафиксированное прошлое")
        by_id[action.name] = Action.from_dict(payload)
    edited.actions = list(by_id.values())
    return invalidate(edited, name=name, parent=schedule.name)


def freeze_selection(schedule: ScheduleCandidate, action_ids: list[str], *, name: str,
                     contract: BlockContract) -> PlanNode:
    """Сохранить проверенную последовательность с относительными временами."""
    require_checked(schedule)
    validate_routine_bindings(schedule)
    actions = [a.clone() for a in schedule.actions if a.name in action_ids]
    if not actions or len(actions) != len(action_ids) or len(set(action_ids)) != len(action_ids):
        raise PlannerError("SELECTION_INVALID", "Выберите существующие действия")
    origin = min(a.start_s for a in actions)
    for action in actions:
        action.start_s -= origin
        action.block_id = name
        action.locked = True
    goals = Goals(name="block-goals")
    for action in actions:
        goals.add(schedule.goals.get(action.goal_id).clone())
    definitions = routine_definitions_for(goals.get_items(), schedule.scenario.config.get("routine_definitions", {}))
    node = PlanNode(name=name, level="block", mode="FROZEN", actions=actions, goals=goals,
                    routine_definitions=definitions, contract=contract.clone())
    node.provenance = {"parent_schedule": schedule.name, "checked_hash": schedule.checked_hash,
                       "check_level": schedule.diagnostics.get("check_level"), "content_hash": node_hash(node)}
    return node


def insert_block(schedule: ScheduleCandidate, block: PlanNode, start_s: float, state: dict,
                 *, name: str, placement_id: str | None = None, goal_mapping: dict | None = None,
                 recheck: bool = False) -> ScheduleCandidate:
    """Вставить версию с новыми целями или явным соответствием незапланированным целям.

Новые goal IDs нужны при повторном использовании шаблона; исходные цели не
считаются автоматически выполненными. Существующие действия не удаляются.
"""
    duration = validate_placement(block, start_s, state, schedule.scenario, recheck=recheck)
    result = schedule.clone()
    definitions = block_routine_definitions(block)
    if definitions:
        result.scenario.config = {**result.scenario.config, "routine_definitions": merge_routine_definitions(
            result.scenario.config.get("routine_definitions", {}), definitions)}
    placement_id = placement_id or block.name
    if any(p.name == placement_id for p in result.blocks):
        raise PlannerError("BLOCK_DUPLICATE", "Такой ID размещения уже существует")
    additions = []
    existing = {a.name for a in result.actions}
    goals = {g.name for g in result.goals.get_items()}
    occupied_goals = {a.goal_id for a in result.actions}
    mapping, action_map = {}, {}
    source_actions = flatten_node(block)
    source_goals = {}

    def collect_goals(node):
        for goal in node.goals.get_items() if node.goals is not None else []:
            source_goals[goal.name] = goal
        for child in node.children:
            collect_goals(child)

    collect_goals(block)
    protected = protected_action_paths(block)
    if goal_mapping is not None and (not isinstance(goal_mapping, dict)
            or any(not isinstance(k, str) or not k or not isinstance(v, str) or not v
                   for k, v in goal_mapping.items())):
        raise PlannerError("BLOCK_GOAL_MAPPING_INVALID", "Соответствие целей должно содержать непустые строковые ID")
    if set(goal_mapping or {}) - {a.goal_id for a in source_actions}:
        raise PlannerError("BLOCK_GOAL_UNKNOWN", "Соответствие содержит неизвестную цель шаблона")
    # Сначала полная карта: ссылки вперёд, назад и между дочерними узлами
    # должны разрешаться одинаково, независимо от порядка обхода дерева.
    new_goals = set()
    for original in source_actions:
        action_id = f"{placement_id}:{original.name}"
        if action_id in existing:
            raise PlannerError("BLOCK_DUPLICATE", "Блок уже вставлен")
        existing.add(action_id)
        goal_id = (goal_mapping or {}).get(original.goal_id)
        if goal_id is not None:
            if goal_id not in goals or goal_id in occupied_goals:
                raise PlannerError("BLOCK_GOAL_CONFLICT", "Нужна существующая незапланированная цель", goal_id=goal_id)
            require_same_routine(source_goals.get(original.goal_id), result.goals.get(goal_id))
        else:
            goal_id = f"{placement_id}:{original.goal_id}"
            if goal_id in goals:
                raise PlannerError("BLOCK_GOAL_CONFLICT", "ID новой цели уже занят", goal_id=goal_id)
            new_goals.add(goal_id)
            goals.add(goal_id)
        occupied_goals.add(goal_id)
        mapping[original.goal_id], action_map[original.name] = goal_id, action_id

    for original in source_actions:
        goal_id = mapping[original.goal_id]
        action = original.clone()
        action.name = action_map[original.name]
        action.parameters = rebind_goal_parameters(original.parameters, mapping, schedule.scenario)
        if goal_id in new_goals:
            source_goal = source_goals.get(original.goal_id)
            data = source_goal.to_dict() if source_goal is not None else ObservationGoal(
                name=goal_id, target_id=original.target_id, kind=original.kind, duration_s=original.duration_s,
                resources=original.resources, parameters=deepcopy(original.parameters)).to_dict()
            data.update(name=goal_id, windows=[TimeWindow(name="block-window", start_s=start_s, end_s=start_s + duration).to_dict()])
            data["parameters"] = rebind_goal_parameters(data["parameters"], mapping, schedule.scenario)
            result.goals.add(ObservationGoal.from_dict(data))
        action.goal_id = goal_id
        action.start_s += start_s
        action.locked = original.name in protected
        action.block_id = placement_id
        additions.append(action)
    result.actions = [*result.actions, *additions]
    result.blocks = [*result.blocks, BlockPlacement(name=placement_id, node=block.clone(), start_s=start_s,
                                                   action_map=action_map, goal_map=mapping, created_goal_ids=sorted(new_goals),
                                                   pre_state=deepcopy(state))]
    validate_routine_bindings(result)
    _lock_records(result)
    return invalidate(result, name=name, parent=schedule.name)


def _lock_records(schedule):
    """Полные записи, а не только времена: repair обязан сохранять параметры и IDs."""
    past = schedule.scenario.config.get("past_until_s", 0)
    schedule.scenario.config = dict(schedule.scenario.config, locked_actions=[a.to_dict() for a in schedule.actions
                                                                           if a.locked or a.start_s < past])


def move_block(schedule, placement_id, start_s, state, *, name):
    """Перенести целиком, не меняя содержимое версии и уже начавшиеся действия."""
    result = schedule.clone()
    matches = [p for p in result.blocks if p.name == placement_id]
    if len(matches) != 1:
        raise PlannerError("BLOCK_NOT_FOUND", "Не найдено размещение блока")
    placement = matches[0]
    if (len(set(placement.created_goal_ids)) != len(placement.created_goal_ids)
            or not set(placement.created_goal_ids) <= set(placement.goal_map.values())):
        raise PlannerError('BLOCK_CONTENT_CHANGED', 'Некорректный список целей, созданных блоком')
    past = result.scenario.config.get("past_until_s", 0)
    if any(a.start_s < past for a in result.actions if a.name in placement.action_map.values()):
        raise PlannerError("LOCKED_PLAN", "Начавшийся блок переносить нельзя")
    validate_placement(placement.node, start_s, state, result.scenario, recheck=placement.node.contract is None)
    shift = start_s - placement.start_s
    protected = protected_action_paths(placement.node)
    offsets = {placement.action_map[a.name]: a.start_s for a in flatten_node(placement.node) if a.name in protected}
    for action in result.actions:
        if action.name not in placement.action_map.values():
            continue
        # Для защищённого содержимого та же операция start+offset, что у
        # checker. Накопление old_start+delta даёт иной float на дробной сетке.
        action.start_s = start_s + offsets[action.name] if action.name in offsets else action.start_s + shift
        # Только автоматически созданные цели имеют окно, привязанное к блоку.
        if action.goal_id in placement.created_goal_ids:
            goal = result.goals.get(action.goal_id)
            goal.windows = [TimeWindow(name=w.name, start_s=w.start_s + shift, end_s=w.end_s + shift) for w in goal.windows]
    placement.set({"start_s": start_s, "pre_state": deepcopy(state), "configuration_revalidation": {}})
    _lock_records(result)
    return invalidate(result, name=name, parent=schedule.name)


def advance_horizon(schedule, past_until_s, *, name):
    """Зафиксировать начавшиеся действия и запретить новым попадать в прошлое.

Полный prefix остаётся в плане: модель исполнения пересчитывает причинную
цепочку от исходного состояния. Native checkpoint здесь не предполагается.
"""
    require_checked(schedule)
    old = schedule.scenario.config.get("past_until_s", 0)
    if not old <= past_until_s <= schedule.scenario.horizon_s:
        raise PlannerError("ROLLING_HORIZON", "Отсечка должна двигаться вперёд внутри горизонта")
    result = schedule.clone()
    result.scenario.config = dict(result.scenario.config, past_until_s=past_until_s)
    for action in result.actions:
        if action.start_s < past_until_s:
            action.locked = True
    _lock_records(result)
    return invalidate(result, name=name, parent=schedule.name)
