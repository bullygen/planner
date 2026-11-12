"""Группы имён стандартных условий наблюдения, общие для программы и моделей."""

from mission_planner.errors import PlannerError

# Ключ spacecraft сохранён для совместимости существующих входов аппарата.
GROUPS = ("env", "spacecraft", "science", "obs_other", "urgency", "other")


def predicate_groups(value):
    """Проверить группы ссылок; сами формулы исполняет стандартный контракт L2."""
    if not isinstance(value, dict) or set(value) - set(GROUPS):
        raise PlannerError("OBSERVATION_PREDICATES_INVALID", "Неизвестная группа предикатов наблюдения")
    result = {}
    for group, names in value.items():
        if (
            not isinstance(names, list)
            or any(not isinstance(name, str) or not name for name in names)
            or len(set(names)) != len(names)
        ):
            raise PlannerError(
                "OBSERVATION_PREDICATES_INVALID", "Укажите уникальные имена ConstraintSpec", group=group
            )
        result[group] = list(names)
    return result
