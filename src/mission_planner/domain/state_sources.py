"""Каталог скалярных состояний модели: имена, единицы и явный селектор объекта."""

from copy import deepcopy

from mission_planner.errors import PlannerError
from mission_planner.physics.units import physical_unit


def validate_state_sources(sources):
    """Проверить описание, не объявляя фактические значения или наличие отсчёта."""
    if not isinstance(sources, dict):
        raise PlannerError("STATE_CATALOGUE_INVALID", "Нужен словарь источников состояния")
    for name, source in sources.items():
        if (
            not isinstance(name, str)
            or not name
            or not isinstance(source, dict)
            or set(source) - {"title", "fields", "selector", "resource_id", "sampling"}
            or not isinstance(source.get("title"), str)
            or not source["title"]
            or not isinstance(source.get("fields"), dict)
            or not source["fields"]
            or not isinstance(source.get("selector", {}), dict)
            or "resource_id" in source
            and (not isinstance(source["resource_id"], str) or not source["resource_id"])
            or not isinstance(source.get("sampling"), str)
            or not source["sampling"]
        ):
            raise PlannerError(
                "STATE_CATALOGUE_INVALID", "Нужны поля, единицы, название и способ выборки источника"
            )
        for field, declaration in source["fields"].items():
            if (
                not isinstance(field, str)
                or not field
                or not isinstance(declaration, dict)
                or set(declaration) != {"title", "unit"}
                or not isinstance(declaration["title"], str)
                or not declaration["title"]
            ):
                raise PlannerError("STATE_CATALOGUE_INVALID", "Поле состояния требует названия и единицы")
            physical_unit(declaration["unit"])
    return deepcopy(sources)
