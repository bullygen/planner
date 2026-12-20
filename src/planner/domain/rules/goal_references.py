"""Перепривязка явно объявленных ссылок на цели при размещении блоков."""

from copy import deepcopy
from dataclasses import dataclass

from planner.errors import PlannerError


@dataclass(frozen=True)
class BoundRule:
    """Выражение, глобальные ID его целей и начало локальной оси блока."""
    reference: str
    expression: dict
    goal_ids: tuple[str, ...]
    origin_s: float
    name: str


def rebind_goal_parameters(parameters, goal_map, snapshot):
    """Копировать параметры и перевести внутренние ссылки в ID размещения.

Полная карта передаётся после назначения всех ID, поэтому порядок действий
и вложенность дерева не влияют на результат. Внешние ссылки сохраняются;
их доступность и применимость проверяет модель при полном recheck.
Каталожные ID, имена приборов и произвольные строки не переименовываются.
None означает отсутствие необязательной ссылки.
"""
    fields = snapshot.goal_reference_fields
    result = deepcopy(parameters)
    for field in (key for key, cardinality in fields.items() if cardinality == "one"):
        value = result.get(field)
        if value is None:
            continue
        if not isinstance(value, str) or not value:
            raise PlannerError("BLOCK_GOAL_REFERENCE_INVALID", "Ссылка на цель должна быть непустым ID", field=field)
        result[field] = goal_map.get(value, value)
    for field in (key for key, cardinality in fields.items() if cardinality == "many"):
        values = result.get(field)
        if values is None:
            continue
        if not isinstance(values, list) or not values or any(not isinstance(v, str) or not v for v in values):
            raise PlannerError("BLOCK_GOAL_REFERENCE_INVALID", "Нужен непустой список ID целей", field=field)
        result[field] = [goal_map.get(value, value) for value in values]
    return result


def placed_nodes(placements):
    """Обход размещённых узлов с началом локальной оси и путём правила."""
    def visit(placement, node, origin, path):
        yield placement, node, origin, path
        for child in node.children:
            yield from visit(placement, child, origin + child.offset_s, path + '/' + child.name)

    for placement in placements:
        yield from visit(placement, placement.node, placement.start_s, 'blocks/' + placement.name)


def node_goal_ids(node):
    for action in node.actions:
        yield action.goal_id
    for child in node.children:
        yield from node_goal_ids(child)


def snapshot_rules(snapshot, goals, accepts):
    """Построить карту целей один раз, когда найдено первое подходящее правило."""
    mapping = None
    for index, raw in enumerate(snapshot.config.get('constraints', [])):
        rule = raw.to_dict() if hasattr(raw, 'to_dict') else raw
        if accepts(rule):
            if mapping is None:
                mapping = {goal.name: goal.name for goal in goals}
            yield rule, mapping, f'config.constraints[{index}]:{rule.get("name", "")}'


def bound_block_rules(placements, accepts, bind, *, sandbox, invalid_mapping):
    """Привязать правила к области узла без копирования действий и их параметров."""
    for placement, node, origin, path in placed_nodes(placements):
        mapping = None
        for index, rule in enumerate(node.constraints):
            if not accepts(rule):
                continue
            if mapping is None:
                mapping = {}
                for key in node_goal_ids(node):
                    if key in mapping or key not in placement.goal_map:
                        raise PlannerError('BLOCK_CONTENT_CHANGED', invalid_mapping, block=placement.name)
                    mapping[key] = placement.goal_map[key]
            yield bind(rule, mapping, reference=f'{path}.constraints[{index}]:{rule.name}',
                       origin_s=origin, sandbox=sandbox)
