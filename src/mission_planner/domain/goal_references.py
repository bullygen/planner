"""Перепривязка явно объявленных ссылок на цели при размещении блоков."""

from copy import deepcopy
from mission_planner.errors import PlannerError


def rebind_goal_parameters(parameters, goal_map, scenario):
    """Копировать параметры и перевести внутренние ссылки в ID размещения.

Полная карта передаётся после назначения всех ID, поэтому порядок действий
и вложенность дерева не влияют на результат. Внешние ссылки сохраняются;
их доступность и применимость проверяет сценарий при полном recheck.
Каталожные ID, имена приборов и произвольные строки не переименовываются.
None означает отсутствие необязательной ссылки.
"""
    fields = scenario.goal_reference_fields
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
