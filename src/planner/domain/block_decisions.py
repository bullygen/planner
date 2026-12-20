"""Общий L1/L2: перенос целого защищённого блока.

Здесь только размещение сохранённого дерева и временная сетка. Envelope —
раннее условие, а не новое состояние антенны/КА; физический forward pass
остаётся у модели L3. Модели ресурсов и научные веса не добавляются.
"""

import math
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR

from planner.domain.hierarchy import protected_action_paths, template_actions_at_placement, validate_node
from planner.errors import PlannerError


def rigid_placement(intent, placement_id):
    """Найти размещение и проверить, что L1 не меняет его внутренние действия."""
    matches = [p for p in intent.blocks if p.name == placement_id]
    if len(matches) != 1:
        raise PlannerError('BLOCK_NOT_FOUND', 'block_start требует ID существующего размещения', placement_id=placement_id)
    placement = matches[0]
    validate_node(placement.node)
    actions = template_actions_at_placement(placement, snapshot=intent.snapshot)
    if set(placement.action_map) != protected_action_paths(placement.node):
        raise PlannerError('BLOCK_NOT_RIGID', 'Сначала зафиксируйте содержимое перемещаемого блока')
    if (len(set(placement.created_goal_ids)) != len(placement.created_goal_ids)
            or not set(placement.created_goal_ids) <= set(placement.goal_map.values())):
        raise PlannerError('BLOCK_CONTENT_CHANGED', 'Некорректный список целей, созданных блоком')
    known = {g.name for g in intent.goals.get_items()}
    if not set(placement.goal_map.values()) <= known:
        raise PlannerError('BLOCK_CONTENT_CHANGED', 'Цели блока отсутствуют в intent')
    return placement, actions


def block_start_domains(intent, variables):
    """Конечная сетка задаётся первым/последним индексом, без массива всех стартов."""
    domains, members, selected = {}, set(), set()
    q = intent.snapshot.time_quantum_s
    for index, spec in enumerate(variables):
        if spec.get('kind') != 'block_start':
            continue
        if set(spec) - {'kind', 'placement_id', 'bounds', 'type'} or spec.get('type', 'float') != 'float':
            raise PlannerError('BLOCK_VARIABLE_INVALID', 'block_start: placement_id, bounds в секундах; сетка применяется автоматически')
        key = spec.get('placement_id')
        if not isinstance(key, str) or key in selected:
            raise PlannerError('BLOCK_VARIABLE_INVALID', 'Для размещения нужна одна block_start variable')
        placement, actions = rigid_placement(intent, key)
        if any(a.start_s < intent.snapshot.config.get('past_until_s', 0.) for a in actions):
            raise PlannerError('LOCKED_PLAN', 'Уже начавшийся блок нельзя включать в поиск сдвига')
        # Все внутренние offsets должны сохранять общую фазу сетки.
        phase = (placement.start_s - actions[0].start_s) % q
        if any(abs((a.start_s-placement.start_s+phase)/q - round((a.start_s-placement.start_s+phase)/q)) > 1e-8
               for a in actions):
            raise PlannerError('TIME_GRID', 'Внутренние времена блока несовместимы с сеткой модели')
        lower, upper = spec['bounds']
        # JSON задаёт десятичные секунды: .3/.1 не должно исключать точку .3
        # из singleton bounds из-за двоичного округления до 2.9999999999999996.
        dq, dp = Decimal(str(q)), Decimal(str(phase))
        first = int(((Decimal(str(lower))-dp)/dq).to_integral_value(rounding=ROUND_CEILING))
        last = int(((Decimal(str(upper))-dp)/dq).to_integral_value(rounding=ROUND_FLOOR))
        if first > last:
            raise PlannerError('BLOCK_START_GRID_EMPTY', 'bounds не содержат ни одного начала блока на сетке')
        domains[index] = (phase, first, last)
        selected.add(key)
        members.update(placement.goal_map.values())
    if domains and any(v.get('goal_id') in members for v in variables if v.get('kind') != 'block_start'):
        raise PlannerError('DECISION_CONFLICT', 'Внутренние цели block_start нельзя одновременно менять отдельными variables')
    if domains and any(v.get('kind') == 'decision' and (v.get('path') or [None])[0] == 'block_starts_s' for v in variables):
        raise PlannerError('DECISION_CONFLICT', 'block_starts_s задаётся только специализированной block_start variable')
    return domains


def quantized_start(value, domain, quantum_s):
    """Ближайшая разрешённая точка временной сетки внутри объявленных bounds."""
    phase, first, last = domain
    if not math.isfinite(value):
        raise PlannerError('BLOCK_STARTS_INVALID', 'Старт блока должен быть конечным')
    index = min(last, max(first, round((value-phase)/quantum_s)))
    return float(Decimal(str(phase)) + index * Decimal(str(quantum_s)))


def prepare_block_starts(intent):
    """Применить явные размещения тем же move_block, что использует ручной API.

    Несовместимые окна/envelope остаются ошибками допустимости кандидата.
    Полные записи locked действий не восстанавливаются по одному имени цели.
    """
    requests = intent.decisions.get('block_starts_s', {})
    if not isinstance(requests, dict):
        raise PlannerError('BLOCK_STARTS_INVALID', 'В block_starts_s укажите начало в секундах для каждого ID размещения')
    if not requests:
        return intent
    prepared = []
    fixed = {row['name']: row for row in intent.snapshot.config.get('locked_actions', [])}
    unchanged = True
    for key, start in requests.items():
        if not isinstance(key, str) or type(start) not in (int, float) or not math.isfinite(start):
            raise PlannerError('BLOCK_STARTS_INVALID', 'Нужны ID размещения и конечный старт в секундах')
        placement, actions = rigid_placement(intent, key)
        for action in actions:
            value = (action.start_s + start - placement.start_s) / intent.snapshot.time_quantum_s
            if abs(value-round(value)) > 1e-8:
                raise PlannerError('TIME_GRID', 'Перенос блока выводит его действие из временной сетки')
            if action.name in fixed and fixed[action.name] != action.to_dict():
                raise PlannerError('BLOCK_CONTENT_CHANGED', 'locked запись расходится с сохранённым блоком', action=action.name)
        unchanged &= start == placement.start_s and all(fixed.get(a.name) == a.to_dict() for a in actions)
        prepared.append((key, start, actions))
    if unchanged:
        return intent
    from planner.domain import Action, ScheduleCandidate
    from planner.domain.plans import clone_search_intent, move_block, schedule_approximation
    result = clone_search_intent(intent)
    records = {a.name: a.clone() for a in result.initial_schedule.actions} if result.initial_schedule else {}
    records.update({key: Action.from_dict(row) for key, row in fixed.items()})
    for _, _, actions in prepared:
        for action in actions:
            if action.name in records and records[action.name].to_dict() != action.to_dict():
                raise PlannerError('BLOCK_CONTENT_CHANGED', 'Исходное приближение изменило защищённое действие', action=action.name)
            records[action.name] = action
    draft = ScheduleCandidate(name=result.name+'-blocks', snapshot=result.snapshot, goals=result.goals,
                              blocks=result.blocks, actions=list(records.values()))
    for key, start, _ in prepared:
        placement = next(p for p in draft.blocks if p.name == key)
        draft = move_block(draft, key, start, placement.pre_state, name=draft.name)
    result.snapshot, result.goals, result.blocks = draft.snapshot, draft.goals, draft.blocks
    result.initial_schedule = schedule_approximation(draft)
    return result


def prepare_block_candidate(intent):
    """Неудачное размещение — сохранённый INFEASIBLE, не авария всего L1 поиска."""
    try:
        return prepare_block_starts(intent), None
    except PlannerError as error:
        if error.code not in {'0135_BLOCK_BOUNDS', '0158_BLOCK_PRECONDITION_UNSATISFIED', '0219_CONFIG_HASH_MISMATCH', '0646_LOCKED_PLAN'}:
            raise
        from planner.domain import ScheduleCandidate, Violation
        return intent, ScheduleCandidate(name='block-placement-infeasible-'+intent.name, snapshot=intent.snapshot.clone(),
            goals=intent.goals.clone(), blocks=[p.clone() for p in intent.blocks], status='INFEASIBLE',
            repaired_decisions=dict(intent.decisions),
            violations=[Violation(name='block-placement', code=error.code, message=error.message)],
            diagnostics={'stop_reason': 'block_placement_rejected', 'block_placement_error': error.to_dict()})
