"""Общая иерархия всех сценариев; физические envelopes не заменяют расчёт L3.

Вложенные offset_s задаются от начала родителя. bounds ограничивают размещение
целого узла в системе времени родителя. Имена параметров — пути вида
actions/scan-0/duration_s или children/routine/actions/scan/parameters/power_w.
"""

import math
from copy import deepcopy
from types import SimpleNamespace

from planner.domain.models import PlanNode, Violation
from planner.domain.rules.goal_references import rebind_goal_parameters
from planner.errors import PlannerError
from planner.domain.content import digest

LEVELS = ("mission", "campaign", "session", "block", "routine", "action")
IMMUTABLE = ("FROZEN", "REFERENCE")


def node_hash(node):
    """Содержание версии без имени, ссылки и provenance, но со всеми внутренностями."""
    data = node.to_dict()
    for key in ("name", "mode", "reference", "reference_hash", "provenance", "payload_refs"):
        data.pop(key, None)
    return digest(data)


def configuration_hash(scenario):
    """Физический контекст, эпоха и профиль без размещения и отсечки прошлого.

Продление horizon само по себе не меняет исходное физическое состояние.
Реализации engines дополнительно закрепляются manifest каждого запуска;
данный hash не заменяет повторный L3 после вставки блока.
Определения процедур закреплены отдельно в содержимом блока и hashes целей:
добавление неиспользуемой библиотечной записи не меняет физический контекст.
"""
    return digest({"scenario": scenario.scenario, "epoch_utc": scenario.epoch_utc,
                   "frame": scenario.frame, "time_scale": scenario.time_scale,
                   "time_quantum_s": scenario.time_quantum_s, "sandbox": scenario.sandbox,
                   "profile": scenario.profile.to_dict(),
                   "config": {k: v for k, v in scenario.config.items()
                              if k not in ("locked_actions", "past_until_s", "routine_definitions")}})


def flatten_node(node):
    """Развернуть сохранённое дерево в относительные действия; это ещё не expansion.

Сериализованное содержимое macro известно checker, но режим запрещает solver
менять его внутренности. Рекурсия ограничена шестью уровнями спецификации.
"""
    actions, names = [], set()

    def visit(current, offset, path, parent_level=-1):
        level = LEVELS.index(current.level)
        if level <= parent_level or current.name in names or len(names) >= 10_000:
            raise PlannerError("HIERARCHY_INVALID", "Нарушены уровни, уникальность ID или бюджет дерева")
        names.add(current.name)
        local_ids = set()
        for source in current.actions:
            if source.name in local_ids or len(actions) >= 100_000:
                raise PlannerError("HIERARCHY_INVALID", "Повторное действие или превышен бюджет блока")
            local_ids.add(source.name)
            action = source.clone()
            action.name = "/".join((*path, source.name))
            action.start_s += offset
            actions.append(action)
        for child in current.children:
            visit(child, offset + child.offset_s, (*path, child.name), level)

    visit(node, 0., ())
    if not actions:
        raise PlannerError("BLOCK_EMPTY", "Узел не содержит действий")
    if len({a.goal_id for a in actions}) != len(actions):
        raise PlannerError("BLOCK_GOAL_DUPLICATE", "Каждому действию блока нужна отдельная цель")
    return actions


def protected_action_paths(node):
    """Режим дочернего узла действует даже внутри FREE родителя."""
    protected = set()

    def visit(current, path=(), parent_locked=False):
        locked = parent_locked or current.mode != "FREE"
        if locked:
            protected.update("/".join((*path, action.name)) for action in current.actions)
        for child in current.children:
            visit(child, (*path, child.name), locked)

    visit(node)
    return protected


def template_actions_at_placement(placement, *, scenario):
    """Развернуть исходный шаблон в глобальные IDs/времена размещения.

Используется при материализации неизменных миссионных блоков. Фактические
изменения FREE действий здесь не восстанавливаются: они хранятся в schedule.
Ссылки переводятся той же декларацией, что при первоначальном insert_block.
"""
    sources = flatten_node(placement.node)
    if (set(placement.action_map) != {a.name for a in sources}
            or set(placement.goal_map) != {a.goal_id for a in sources}
            or len(set(placement.action_map.values())) != len(sources)
            or len(set(placement.goal_map.values())) != len(sources)):
        raise PlannerError("BLOCK_CONTENT_CHANGED", "Неполное или неоднозначное соответствие целей блока")
    protected = protected_action_paths(placement.node)
    for action in sources:
        action.set({"name": placement.action_map[action.name], "goal_id": placement.goal_map[action.goal_id],
                    "parameters": rebind_goal_parameters(action.parameters, placement.goal_map, scenario),
                    "start_s": placement.start_s + action.start_s,
                    "block_id": placement.name, "locked": action.name in protected})
    return sources


def contract_placements(placement, *, realized=None):
    """Контракты действуют на каждом уровне, в общей временной оси сценария."""
    def visit(node, offset, path):
        if node.contract is not None:
            local = flatten_node(node)
            yield SimpleNamespace(name="/".join((placement.name, *path)), node=node,
                start_s=placement.start_s + offset,
                action_map={a.name: placement.action_map["/".join((*path, a.name))] for a in local})
        for child in node.children:
            yield from visit(child, offset + child.offset_s, (*path, child.name))
    yield from visit(realized if realized is not None else placement.node, 0., ())


def realized_node(placement, actions, *, scenario):
    """Копия дерева с фактическими FREE действиями; immutable версии сохраняются.

Функция используется после проверки action_map. Начало узла остаётся его
anchor, конец определяется актуальными действиями, включая потомков.
"""
    result = placement.node.clone()
    protected = protected_action_paths(placement.node)
    local_goals = {v: k for k, v in placement.goal_map.items()}

    def update(current, offset=0., path=()):
        for action in current.actions:
            key = "/".join((*path, action.name))
            if key in protected:
                continue
            placed = actions[placement.action_map[key]]
            data = placed.to_dict() | {"name": action.name, "goal_id": action.goal_id,
                "block_id": action.block_id, "locked": action.locked,
                "start_s": placed.start_s - placement.start_s - offset}
            data["parameters"] = rebind_goal_parameters(placed.parameters, local_goals, scenario)
            try:
                action.set({k: v for k, v in data.items() if k != "type"})
            except (ValueError, TypeError) as error:
                raise PlannerError("BLOCK_BOUNDS", "FREE действие вышло за начало узла") from error
        for child in current.children:
            update(child, offset + child.offset_s, (*path, child.name))

    update(result)
    return result


def external_transition_violations(placement, actions):
    """Соседи конкретного узла, включая действия родителя и соседних ветвей.

При одинаковом времени границы проверяются все соседи. Порядок элементов
schedule.actions не выбирает произвольного представителя одновременных действий.
"""
    allowed = placement.node.contract.allowed_external_transitions
    if not allowed:
        return []
    members = set(placement.action_map.values())
    begin = placement.start_s
    end = begin + max(a.get_end_s() for a in flatten_node(placement.node))
    external = [a for a in actions if a.name not in members]
    before = [a for a in external if a.get_end_s() <= begin]
    after = [a for a in external if a.start_s >= end]
    last_end = max((a.get_end_s() for a in before), default=None)
    first_start = min((a.start_s for a in after), default=None)
    adjacent = [("before", a) for a in before if a.get_end_s() == last_end]
    adjacent += [("after", a) for a in after if a.start_s == first_start]
    rejected = sorted(((side, a) for side, a in adjacent if a.kind not in allowed),
                      key=lambda item: (item[1].start_s, item[1].name))
    if not rejected:
        return []
    return [Violation(name="external-transition-" + placement.name,
        code="0145_BLOCK_EXTERNAL_TRANSITION",
        message=f"Блок {placement.name}: тип соседнего внешнего действия не разрешён контрактом",
        activity_ids=[a.name for _, a in rejected], time_range=[begin, end],
        observed=[{"action_id": a.name, "kind": a.kind, "side": side} for side, a in rejected],
        limit=allowed, causal_tags=["block_external_transition", placement.name])]


def validate_node(node):
    """Проверить режимы/относительные времена/локальные ограничения на всех уровнях."""
    return _validated_node(node)[0]


def _validated_node(node):
    actions = flatten_node(node)
    duration = max(a.get_end_s() for a in actions)
    if node.mode == "FROZEN" and node.provenance.get("content_hash") != node_hash(node):
        raise PlannerError("FROZEN_BLOCK_CHANGED", "Изменено содержимое зафиксированной версии блока")
    if node.mode == "REFERENCE" and (not node.reference or node.reference_hash != node_hash(node)):
        raise PlannerError("REFERENCE_CHANGED", "Содержимое не совпадает с immutable ссылкой")
    if node.contract and node.contract.duration and duration > node.contract.duration.get("nominal", duration) + 1e-8:
        raise PlannerError("BLOCK_DURATION", "Внутренние действия превышают номинальную длительность контракта")
    for child in node.children:
        span = validate_node(child)
        if child.bounds and not any(w.start_s <= child.offset_s and child.offset_s + span <= w.end_s
                                    for w in child.bounds):
            raise PlannerError("BLOCK_BOUNDS", "Дочерний узел не помещается в собственные bounds", node=child.name)
    by_goal = {a.goal_id: a for a in actions}
    for constraint in node.constraints:
        if constraint.kind == "soft":
            from planner.domain.preferences import bind_preference, preference_report
            preference = bind_preference(constraint, {a.goal_id: a.goal_id for a in actions}, reference=constraint.name)
            preference_report([preference], actions)
            continue
        rule = constraint.expression
        if rule.get("kind") == "precedence":
            if not all(isinstance(rule.get(key), str) and rule[key] for key in ("before", "after")):
                raise PlannerError("BLOCK_CONSTRAINT_INVALID", "Предшествование требует ID двух целей",
                                   constraint=constraint.name)
            before, after = by_goal.get(rule["before"]), by_goal.get(rule["after"])
            minimum, maximum = rule.get("min_gap_s", 0), rule.get("max_gap_s")
            bounded = "max_gap_s" in rule
            if (type(minimum) not in (int, float) or not math.isfinite(minimum) or minimum < 0
                    or bounded and (type(maximum) not in (int, float)
                        or not math.isfinite(maximum) or maximum < minimum)):
                raise PlannerError("BLOCK_CONSTRAINT_INVALID", "Неверные пределы разрыва между действиями",
                                   constraint=constraint.name)
            gap = after.start_s - before.get_end_s() if before is not None and after is not None else None
            valid = gap is not None and gap >= minimum and (not bounded or gap <= maximum)
        elif rule.get("kind") == "formula":
            from planner.domain.formula_constraints import bind_formula, formula_satisfied
            bound = bind_formula(constraint, {a.goal_id: a.goal_id for a in actions}, reference=constraint.name)
            valid = all(formula_satisfied(bound, start_s=by_goal[key].start_s,
                        duration_s=by_goal[key].duration_s, parameters=by_goal[key].parameters) for key in bound.goal_ids)
        else:
            raise PlannerError("CONSTRAINT_UNSUPPORTED", "Неизвестное локальное ограничение блока")
        if not valid:
            raise PlannerError("BLOCK_CONSTRAINT", "Нарушено ограничение узла", constraint=constraint.name)
    return duration, actions


def validate_placement(node, start_s, state, scenario, *, recheck=False):
    """Envelope — необходимое условие вставки; downstream всегда требует check/L3."""
    return _validated_placement(node, start_s, state, scenario, recheck=recheck)[0]


def _validated_placement(node, start_s, state, scenario, *, recheck=False):
    duration, actions = _validated_node(node)
    if not math.isfinite(start_s) or start_s < scenario.config.get("past_until_s", 0):
        raise PlannerError("LOCKED_PLAN", "Нельзя вставлять или сдвигать действия в прошлое")
    if start_s < 0 or start_s + duration > scenario.horizon_s:
        raise PlannerError("BLOCK_BOUNDS", "Блок выходит за горизонт")
    if node.bounds and not any(w.start_s <= start_s and start_s + duration <= w.end_s for w in node.bounds):
        raise PlannerError("BLOCK_BOUNDS", "Блок не помещается в bounds")
    contract = node.contract
    if recheck and contract is None and node.mode not in IMMUTABLE:
        return duration, actions  # новая ветвь обязательно проходит полный check; envelope не переиспользуется
    if contract is None:
        raise PlannerError("BLOCK_PRECONDITION_UNSATISFIED", "Отсутствует контракт блока")
    if configuration_hash(scenario) not in contract.validated_config_hashes:
        raise PlannerError("CONFIG_HASH_MISMATCH", "Блок проверен для другой конфигурации")
    for key, bounds in contract.pre_state_envelope.items():
        value = state.get(key)
        if not isinstance(value, (int, float)) or not math.isfinite(value) or not bounds[0] <= value <= bounds[1]:
            raise PlannerError("BLOCK_PRECONDITION_UNSATISFIED", "Начальное состояние вне envelope", resource=key)
    if contract.start_windows and not any(w.start_s <= start_s < w.end_s for w in contract.start_windows):
        raise PlannerError("BLOCK_PRECONDITION_UNSATISFIED", "Старт блока вне разрешённого окна")
    return duration, actions


def reference_node(node, *, name):
    """Ссылка несёт точный снимок содержимого; чтение не зависит от изменяемого имени."""
    validate_node(node)
    if node.mode not in IMMUTABLE:
        raise PlannerError("PLAN_RECHECK_REQUIRED", "Ссылка создаётся на зафиксированную версию")
    result = node.clone()
    result.set({"name": name, "mode": "REFERENCE", "reference": node.name,
                "reference_hash": node_hash(node), "provenance": {"referenced_version": node.name}})
    return result


def fork_node(node, *, name, mode="FREE", allowed_parameters=None, parameter_bounds=None):
    """Редактируемая ветвь не наследует утверждение о физической проверке."""
    validate_node(node)
    if mode not in ("FREE", "PARAMETERIZED", "EXPANDABLE"):
        raise PlannerError("BLOCK_MODE", "Fork создаётся в редактируемом режиме")
    result = node.clone()
    result.set({"name": name, "mode": mode, "reference": None, "reference_hash": None,
                "contract": None, "allowed_parameters": allowed_parameters or [],
                "parameter_bounds": parameter_bounds or {},
                "provenance": {"fork_of": node.name, "fork_hash": node_hash(node)}})
    for action in result.actions:
        action.locked = False
    return result


def edit_node(node, changes, *, name):
    """FREE редактирует структуру; PARAMETERIZED — только объявленные поля и домены."""
    validate_node(node)
    if node.mode in IMMUTABLE or node.mode == "EXPANDABLE":
        raise PlannerError("BLOCK_IMMUTABLE", "Сначала создайте fork или явно раскройте macro")
    payload = node.to_dict()
    for change in changes:
        path = change["path"]
        parts = path.split("/")
        if not parts or any(not part for part in parts):
            raise PlannerError("BLOCK_PARAMETER", "Пустой путь параметра")
        if node.mode == "PARAMETERIZED":
            if path not in node.allowed_parameters or path not in node.parameter_bounds:
                raise PlannerError("BLOCK_PARAMETER", "Параметр и его область должны быть явно разрешены", path=path)
            domain, value = node.parameter_bounds[path], change["value"]
            if "enum" in domain:
                valid = value in domain["enum"]
            else:
                valid = (type(value) in (int, float) and math.isfinite(value)
                         and domain.get("minimum", -math.inf) <= value <= domain.get("maximum", math.inf)
                         and bool(set(domain) & {"minimum", "maximum"}))
            if not valid:
                raise PlannerError("BLOCK_PARAMETER_BOUNDS", "Параметр вне разрешённой области", path=path)
        if parts[0] not in ("actions", "children", "bounds", "constraints", "offset_s", "goals"):
            raise PlannerError("BLOCK_PARAMETER", "Системные поля версии не редактируются")
        target = payload
        for part in parts[:-1]:
            if isinstance(target, list):
                matches = [item for item in target if isinstance(item, dict) and item.get("name") == part]
                if len(matches) != 1:
                    raise PlannerError("BLOCK_PARAMETER", "Не найден однозначный ID в пути", path=path)
                target = matches[0]
                if target.get("type") == "PlanNode" and target.get("mode") != "FREE":
                    raise PlannerError("BLOCK_IMMUTABLE", "Вложенный узел защищён собственным режимом")
            elif isinstance(target, dict) and part in target:
                target = target[part]
            else:
                raise PlannerError("BLOCK_PARAMETER", "Неизвестный путь параметра", path=path)
        if not isinstance(target, dict) or parts[-1] not in target:
            raise PlannerError("BLOCK_PARAMETER", "Разрешено изменять только существующее поле", path=path)
        if parts[-1] in ("mode", "name", "reference", "reference_hash", "locked", "block_id", "provenance"):
            raise PlannerError("BLOCK_PARAMETER", "Идентичность и режим меняются отдельной операцией")
        target[parts[-1]] = deepcopy(change["value"])
    payload.update(name=name, contract=None, provenance={"parent_version": node.name, "parent_hash": node_hash(node)})
    result = PlanNode.from_dict(payload)
    def protected_nodes(current):
        found = {}
        for child in current.children:
            if child.mode != "FREE":
                found[child.name] = (child.mode, node_hash(child))
            found.update(protected_nodes(child))
        return found
    before, after = protected_nodes(node), protected_nodes(result)
    # Полная замена children не служит обходом ограничений дочернего узла.
    def all_nodes(current):
        return {child.name: child for child in current.children} | {
            key: value for child in current.children for key, value in all_nodes(child).items()}
    for key, signature in before.items():
        if key in all_nodes(result) and after.get(key) != signature:
            raise PlannerError("BLOCK_IMMUTABLE", "Замена children меняет защищённый дочерний узел")
    validate_node(result)
    return result


def expand_node(node, *, name):
    """Раскрытие macro требует собственного флага; вложенные режимы сохраняются."""
    validate_node(node)
    if node.mode != "EXPANDABLE" or not node.expansion_allowed:
        raise PlannerError("BLOCK_EXPANSION_FORBIDDEN", "Для этого macro не разрешено раскрытие")
    result = fork_node(node, name=name)
    result.provenance = {"expanded_from": node.name, "expanded_hash": node_hash(node)}
    return result


def block_violations(schedule, *, revalidate_configuration=False):
    """Независимый checker обнаруживает изменение/пропажу защищённых внутренних действий."""
    errors, seen = [], set()
    actual = {a.name: a for a in schedule.actions}
    for placement in schedule.blocks:
        try:
            _, sources = _validated_node(placement.node)
            protected = protected_action_paths(placement.node)
            if placement.name in seen:
                raise PlannerError("BLOCK_DUPLICATE", "Повторный ID размещения блока")
            seen.add(placement.name)
            if (set(placement.action_map) != {a.name for a in sources}
                    or set(placement.goal_map) != {a.goal_id for a in sources}
                    or len(set(placement.goal_map.values())) != len(sources)
                    or set(placement.action_map.values()) != {a.name for a in schedule.actions if a.block_id == placement.name}):
                raise PlannerError("BLOCK_CONTENT_CHANGED", "Изменён состав действий или correspondence блока")
            for source in sources:
                target_name = placement.action_map.get(source.name)
                action = actual.get(target_name)
                if action is None or placement.goal_map.get(source.goal_id) != action.goal_id:
                    raise PlannerError("BLOCK_CONTENT_CHANGED", "Изменено соответствие действий блока")
                if source.name in protected:
                    expected = source.to_dict() | {"name": target_name, "goal_id": action.goal_id,
                        "start_s": placement.start_s + source.start_s, "block_id": placement.name, "locked": True}
                    expected["parameters"] = rebind_goal_parameters(source.parameters, placement.goal_map,
                                                                   schedule.scenario)
                    if action.to_dict() != expected:
                        raise PlannerError("BLOCK_CONTENT_CHANGED", "Изменены внутренние параметры или относительные времена")
            # FREE действия проверяются в фактическом размещении с локальными
            # constraints дерева; неизменные потомки остаются исходными версиями.
            realized = realized_node(placement, actual, scenario=schedule.scenario)
            span = validate_node(realized)
            if placement.node.bounds and not any(w.start_s <= placement.start_s and placement.start_s + span <= w.end_s
                                                 for w in placement.node.bounds):
                raise PlannerError("BLOCK_BOUNDS", "Размещение нарушает bounds узла")
            receipt = placement.configuration_revalidation
            renewed = (receipt.get("configuration_hash") == configuration_hash(schedule.scenario)
                       and receipt.get("node_hash") == node_hash(placement.node)
                       and receipt.get("start_s") == placement.start_s
                       and bool(receipt.get("telemetry_hash")) and bool(receipt.get("schedule_hash")))
            for contract_placement in contract_placements(placement, realized=realized):
                contract = contract_placement.node.contract
                if not revalidate_configuration and not renewed and configuration_hash(schedule.scenario) not in contract.validated_config_hashes:
                    raise PlannerError("CONFIG_HASH_MISMATCH", "Изменена конфигурация, для которой проверен блок")
                if contract.start_windows and not any(w.start_s <= contract_placement.start_s < w.end_s for w in contract.start_windows):
                    raise PlannerError("BLOCK_PRECONDITION_UNSATISFIED", "Размещение вышло за start window")
                errors.extend(external_transition_violations(contract_placement, schedule.actions))
        except PlannerError as error:
            errors.append(Violation(name=f"block-{len(errors)}", code=error.code, message=error.message,
                                    activity_ids=list(placement.action_map.values())))
    return errors


def block_trace_violations(schedule, trace):
    """Сверить envelopes с измеренными границами и ресурсной трассой L3.

Нет интерполяции неизвестного состояния: отсутствующая граничная величина даёт
BLOCK_STATE_UNAVAILABLE. Векторные компоненты именуются field[index]. Модель передаёт начальные условия
и измерения с фактическим time_s и плоскими именами величин; эта функция не объявляет непрерывную сертификацию.
"""
    samples = {}

    def add(time_s, fields, prefix=""):
        values = samples.setdefault(float(time_s), {})
        for key, value in fields.items():
            if key in ("time_s", "start_s", "end_s"):
                continue
            label = prefix + key
            if type(value) in (float, int) and math.isfinite(value):
                values[label] = value
            elif isinstance(value, list):
                for i, component in enumerate(value):
                    if type(component) in (float, int) and math.isfinite(component):
                        values[f"{label}[{i}]"] = component

    for row in trace:
        if "time_s" in row:
            add(row["time_s"], row)
    errors = []
    actual = {a.name: a for a in schedule.actions}
    for placement in (p for block in schedule.blocks
                      for p in contract_placements(block, realized=realized_node(block, actual,
                                                                               scenario=schedule.scenario))):
        contract = placement.node.contract
        if contract is None:
            continue
        begin = placement.start_s
        end = begin + max(a.get_end_s() for a in flatten_node(placement.node))

        def check(envelope, time_s, stage):
            matched = [values for t, values in samples.items() if abs(t - time_s) <= 1e-7]
            values = {k: v for row in matched for k, v in row.items()}
            for key, bounds in envelope.items():
                value = values.get(key)
                code = None
                if not isinstance(bounds, list) or len(bounds) != 2 or not all(type(v) in (int, float) and math.isfinite(v) for v in bounds) or bounds[0] > bounds[1]:
                    code = "0142_BLOCK_ENVELOPE_INVALID"
                elif value is None:
                    code = "0160_BLOCK_STATE_UNAVAILABLE"
                elif not bounds[0] <= value <= bounds[1]:
                    code = "0158_BLOCK_PRECONDITION_UNSATISFIED" if stage == "pre" else "0143_BLOCK_ENVELOPE_VIOLATION"
                if code:
                    errors.append(Violation(name=f"block-state-{len(errors)}", code=code,
                        message=f"Envelope блока {placement.name}: {stage}, {key}",
                        activity_ids=list(placement.action_map.values()), time_range=[time_s, time_s],
                        observed=value, limit=bounds, causal_tags=["measured_block_boundary"]))

        check(contract.pre_state_envelope, begin, "pre")
        check(contract.post_state_envelope, end, "post")
        if contract.resource_envelopes:
            for time_s in sorted({begin, end, *(t for t in samples if begin <= t <= end)}):
                # Требовать только времена, где есть соответствующая ресурсная таблица,
                # и обе границы; частая attitude telemetry не задаёт шаг ресурсов.
                if time_s in (begin, end) or any(k in samples[time_s] for k in contract.resource_envelopes):
                    check(contract.resource_envelopes, time_s, "resource")
    return errors
