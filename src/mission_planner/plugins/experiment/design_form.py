"""Сохраняемое описание поиска и поля общей формы, без расчёта физики."""

from copy import deepcopy

from mission_planner.app.optimization import optimizer_contract, optimizer_parameters
from mission_planner.errors import PlannerError
from mission_planner.plugins.experiment.system_design import (
    DESIGN_SCENARIO,
    PARAMETER_POLICY,
    normalize_variables,
)


def design_schema():
    """Численные пути выбираются из существующих входов; настройки движка — из каталога."""
    text = {"type": "string", "minLength": 1, "pattern": r"\S"}
    variable = {
        "type": "object",
        "title": "Изменяемая величина",
        "additionalProperties": False,
        "required": ["name"],
        "x-discriminator": "kind",
        "properties": {
            "name": {**text, "title": "Имя величины в результате"},
            "kind": {
                "type": "string",
                "title": "Что выбирать",
                "default": "parameter",
                "enum": ["parameter", "participant"],
                "x-enum-labels": {
                    "parameter": "Значение параметра",
                    "participant": "Участие прибора в наблюдении",
                },
            },
            "targets": {
                "type": "array",
                "title": "Связанные поля",
                "minItems": 1,
                "x-inline": True,
                "x-keep-minimum": True,
                "items": {
                    "type": "object",
                    "title": "Поле",
                    "x-inline": True,
                    "additionalProperties": False,
                    "required": ["path"],
                    "properties": {
                        "input_ref": {
                            **text,
                            "title": "Где менять параметр",
                            "x-empty-label": "Программа опыта",
                            "x-options-from": {"path": ["data", "model_bindings"], "value": "input_ref"},
                        },
                        "path": {
                            "type": "array",
                            "title": "Параметр",
                            "minItems": 1,
                            "items": {"type": ["string", "integer"]},
                            "x-parameter-path": {
                                "system_path": ["data"],
                                "input_field": "input_ref",
                                "policy": deepcopy(PARAMETER_POLICY),
                            },
                        },
                    },
                },
            },
            "bounds": {
                "type": "array",
                "title": "Диапазон значений",
                "minItems": 2,
                "maxItems": 2,
                "items": {"type": "number"},
                "prefixItems": [
                    {"type": "number", "title": "Нижняя граница"},
                    {"type": "number", "title": "Верхняя граница"},
                ],
            },
            "step": {"type": "number", "title": "Шаг допустимых значений", "exclusiveMinimum": 0},
            "component_id": {
                **text,
                "title": "Прибор",
                "x-options-from": {
                    "path": ["data", "components"],
                    "value": "id",
                    "label": "title",
                    "where": {"field": "roles", "contains": "instrument"},
                },
            },
            "observation_ids": {
                "type": "array",
                "title": "Наблюдения с выбираемым участием",
                "minItems": 1,
                "uniqueItems": True,
                "description": "Без списка — все наблюдения с этим прибором.",
                "items": {
                    **text,
                    "title": "Наблюдение",
                    "x-options-from": {"path": ["data", "observations"], "value": "id"},
                },
            },
        },
        "oneOf": [
            {
                "properties": {
                    "kind": {"const": "parameter"},
                    "component_id": False,
                    "observation_ids": False,
                },
                "required": ["targets", "bounds"],
            },
            {
                "properties": {
                    "kind": {"const": "participant"},
                    "targets": False,
                    "bounds": False,
                    "step": False,
                },
                "required": ["component_id"],
            },
        ],
    }
    return {
        "type": "object",
        "title": "Подбор вариантов опыта",
        "additionalProperties": False,
        "description": "Каждый вариант заново проходит планирование и выбранные физические модели. Используются общие критерии состава; одна модель без общих критериев использует свои. Исходные входы сохраняются.",
        "required": ["variables"],
        "x-module-settings": {
            "kind": "outer",
            "scenario": DESIGN_SCENARIO,
            "engine": "engine",
            "parameters": "parameters",
            "mode": "mode",
        },
        "properties": {
            "engine": {**text, "title": "Алгоритм поиска", "default": "nsga"},
            "mode": {
                "type": "string",
                "title": "Результат поиска",
                "default": "pareto",
                "enum": ["pareto", "extrema"],
                "x-enum-labels": {
                    "pareto": "Компромиссы между критериями",
                    "extrema": "Лучший вариант по каждому критерию",
                },
            },
            "variables": {
                "type": "array",
                "title": "Что изменять",
                "minItems": 1,
                "x-unique-key": "name",
                "items": variable,
            },
            "parameters": {"type": "object", "title": "Настройки алгоритма", "default": {}},
            "repair_limit": {
                "type": "integer",
                "minimum": 0,
                "maximum": 100,
                "title": "Предел исправлений расписания",
                "default": 3,
            },
        },
    }


def checked_design_settings(planner, product, settings):
    """Проверить выбранный модуль и существование полей до запуска поиска."""
    from mission_planner.plugins.experiment.system_bindings import (
        BINDINGS_FORMAT,
        bind_system,
        read_bound_system,
    )

    if not isinstance(settings, dict) or set(settings) - {
        "engine",
        "mode",
        "variables",
        "parameters",
        "repair_limit",
    }:
        raise PlannerError("SYSTEM_DESIGN_INVALID", "Неверные поля настройки поиска")
    engine = planner.registry.get("outer", settings.get("engine", "nsga"))
    mode = settings.get("mode", "pareto")
    modes = optimizer_contract(engine)
    if DESIGN_SCENARIO not in engine.spec.scenarios or mode not in ("pareto", "extrema") or mode not in modes:
        raise PlannerError("SYSTEM_DESIGN_INVALID", "Модуль не поддерживает выбранный поиск по составу")
    optimizer_parameters({"parameters": settings.get("parameters", {})}, modes[mode])
    limit = settings.get("repair_limit", 3)
    if type(limit) is not int or not 0 <= limit <= 100:
        raise PlannerError("REPAIR_LIMIT_INVALID", "Бюджет исправления должен быть целым в [0,100]")
    bound = product if product.format_id == BINDINGS_FORMAT else bind_system(planner, product)
    data = read_bound_system(planner.materialize(bound), require_complete=True)
    normalize_variables(
        data["system"],
        {name: record["snapshot"] for name, record in data["inputs"].items()},
        settings.get("variables"),
    )
    return bound


def design_descriptions(planner, bound, variables):
    """Единицы берутся из объявленной формы или параметров модуля; неизвестные не выводятся из имени."""
    from mission_planner.app.input_forms import forms
    from mission_planner.plugins.experiment.experiment_system import system_schema
    from mission_planner.plugins.experiment.system_bindings import read_bound_system

    available = forms(planner.registry.application_plugins())
    inputs = read_bound_system(planner.materialize(bound))["inputs"]

    def describe(target):
        path = target["path"]
        if target.get("input_ref") is None:
            schema = system_schema()
        else:
            source = inputs[target["input_ref"]]["snapshot"]
            form = available.get(source.get("provenance", {}).get("input_form"))
            schema = form.schema if form else {}
            if "module_parameters" in path:
                index = path.index("module_parameters")
                profile = source.get("scenario", {}).get("profile", {})
                roles = [
                    role
                    for role in ("twin", "observation", "science")
                    if profile.get(role) == path[index + 1]
                ]
                if len(roles) == 1:
                    schema = planner.registry.get(roles[0], path[index + 1]).spec.capabilities.get(
                        "parameters_schema", {}
                    )
                    path = path[index + 2 :]
        for key in path:
            if not isinstance(schema, dict):
                schema = {}
                break
            if type(key) is int:
                prefix = schema.get("prefixItems", [])
                schema = prefix[key] if key < len(prefix) else schema.get("items", {})
            else:
                schema = schema.get("properties", {}).get(key, schema.get("additionalProperties", {}))
        return {
            **deepcopy(target),
            "title": schema.get("title") if isinstance(schema, dict) else None,
            "unit": schema.get("x-unit") if isinstance(schema, dict) else None,
        }

    result = {}
    for spec in variables:
        fields = [describe(target) for target in spec.get("targets", [])]
        units = {field["unit"] for field in fields}
        result[spec["name"]] = {
            "fields": fields,
            "unit": next(iter(units)) if len(units) == 1 else None,
            "kind": spec["kind"],
        }
    return result
