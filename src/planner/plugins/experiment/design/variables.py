"""Объявленные изменения исходного состава и входов для поиска L1.

Переменные меняют только существующие численные поля или участие заранее
описанного прибора. Критерии сравнения, код моделей и имена входов неизменны.
"""

import math
from copy import deepcopy

from planner.errors import PlannerError
from planner.plugins.experiment.forms.inputs import enum_field, kind_variants, number
from planner.ports.schema import checked_repair_limit, finite_number
from planner.runtime.engines.optimization import optimizer_contract, optimizer_parameters

DESIGN_DOMAIN = "system-design"
DESIGN_KEY = "system_design"
PARAMETER_POLICY = {
    "system_prefixes": [["observations"], ["transfers"], ["mounts"], ["horizon_s"]],
    "input_prefixes": [['snapshot', "config"], ['snapshot', "horizon_s"], ["data"]],
    "protected": [
        "objectives",
        "planning_metrics",
        "optimization",
        "profile",
        "gds",
        "constraints",
        "provenance",
        "payload_refs",
        "science_profile",
        "parameter_registry_binding",
    ],
    "module_field": "module_parameters",
    "profile_path": ['snapshot', "profile"],
    "module_roles": ["twin", "observation", "science"],
}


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
            "kind": enum_field(
                "Что выбирать",
                {
                    "parameter": "Значение параметра",
                    "participant": "Участие прибора в наблюдении",
                },
                default="parameter",
            ),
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
                    number("Нижняя граница"),
                    number("Верхняя граница"),
                ],
            },
            "step": number("Шаг допустимых значений", exclusiveMinimum=0),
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
        "oneOf": kind_variants(
            {"parameter": ["targets", "bounds"], "participant": ["component_id"]},
            optional={"parameter": ["step"], "participant": ["observation_ids"]},
        ),
    }
    return {
        "type": "object",
        "title": "Подбор вариантов опыта",
        "additionalProperties": False,
        "description": "Каждый вариант заново проходит планирование и выбранные физические модели. Используются общие критерии состава; одна модель без общих критериев использует свои. Исходные входы сохраняются.",
        "required": ["variables"],
        "x-module-settings": {
            "kind": "outer",
            'domain': DESIGN_DOMAIN,
            "engine": "engine",
            "parameters": "parameters",
            "mode": "mode",
        },
        "properties": {
            "engine": {**text, "title": "Алгоритм поиска", "default": "nsga"},
            "mode": enum_field(
                "Результат поиска",
                {
                    "pareto": "Компромиссы между критериями",
                    "extrema": "Лучший вариант по каждому критерию",
                },
                default="pareto",
            ),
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


def validate_design_settings(planner, settings):
    """Проверить движок и бюджет до привязки физических входов."""
    if not isinstance(settings, dict) or settings.keys() - design_schema()["properties"].keys():
        raise PlannerError("SYSTEM_DESIGN_INVALID", "Неверные поля настройки поиска")
    engine = planner.registry.get("outer", settings.get("engine", "nsga"))
    mode = settings.get("mode", "pareto")
    modes = optimizer_contract(engine)
    if DESIGN_DOMAIN not in engine.spec.domains or mode not in ("pareto", "extrema") or mode not in modes:
        raise PlannerError("SYSTEM_DESIGN_INVALID", "Модуль не поддерживает выбранный поиск по составу")
    optimizer_parameters({"parameters": settings.get("parameters", {})}, modes[mode])
    checked_repair_limit(settings.get("repair_limit", 3))


def _fail(message, **details):
    raise PlannerError("SYSTEM_DESIGN_INVALID", message, **details)


def parameter_target(system, inputs, target):
    """Вернуть контейнер и значение уже существующего физического параметра."""
    if not isinstance(target, dict) or set(target) - {"input_ref", "path"}:
        _fail("Укажите путь и, для модели, имя входа")
    path = target.get("path")
    if not isinstance(path, list) or not path or any(type(part) not in (str, int) for part in path):
        _fail("Путь состоит из имён полей и целых индексов списка")
    name = target.get("input_ref")
    if name is None:
        root = system
        allowed = any(path[: len(prefix)] == prefix for prefix in PARAMETER_POLICY["system_prefixes"])
    else:
        if not isinstance(name, str) or name not in inputs:
            _fail("Вход параметра не входит в закреплённый состав", input_ref=name)
        root = inputs[name]
        allowed = any(path[: len(prefix)] == prefix for prefix in PARAMETER_POLICY["input_prefixes"])
    if PARAMETER_POLICY["module_field"] in path:
        profile = root.get('snapshot', {}).get("profile", {})
        index = path.index(PARAMETER_POLICY["module_field"])
        physical = {profile.get(role) for role in PARAMETER_POLICY["module_roles"]} - {None, ""}
        allowed = allowed and len(path) > index + 2 and path[index + 1] in physical
    if not allowed or any(isinstance(part, str) and part in PARAMETER_POLICY["protected"] for part in path):
        _fail("Это поле не является изменяемым параметром данного опыта", path=path)
    value = root
    for part in path:
        parent = value
        if isinstance(parent, dict) and isinstance(part, str) and part in parent:
            value = parent[part]
        elif isinstance(parent, list) and type(part) is int and 0 <= part < len(parent):
            value = parent[part]
        else:
            _fail("Путь параметра не существует", path=path)
    if type(value) not in (int, float, bool) or not math.isfinite(value):
        _fail("Параметр должен быть известным конечным числом или логическим значением", path=path)
    return parent, value


def normalize_variables(system, inputs, variables):
    """Проверить диапазоны, типы и непересекающиеся назначения перед поиском."""
    from jsonschema import Draft202012Validator
    if not Draft202012Validator(design_schema()["properties"]["variables"]).is_valid(variables):
        _fail("Задайте переменные с именем, допустимым диапазоном и назначением")
    result, names, paths, participants = [], set(), set(), set()
    observations = {row["id"]: row for row in system["observations"]}
    for raw in variables:
        spec = deepcopy(raw)
        name, kind = spec.get("name"), spec.get("kind", "parameter")
        if name in names:
            _fail("Имена переменных должны быть разными и непустыми")
        names.add(name)
        spec["kind"] = kind
        if kind == "participant":
            component = spec.get("component_id")
            ids = spec.get(
                "observation_ids",
                [key for key, row in observations.items() if component in row["instrument_ids"]],
            )
            if not ids or any(key not in observations or component not in observations[key]["instrument_ids"] for key in ids):
                _fail("Выбирать можно участника, уже объявленного в указанных наблюдениях")
            for identity in ids:
                pair = identity, component
                if pair in participants:
                    _fail("Две переменные меняют одного участника одного наблюдения")
                participants.add(pair)
            spec.update(type="bool", bounds=[0, 1], observation_ids=ids)
        else:
            targets = spec["targets"]
            types = set()
            for target in targets:
                _, value = parameter_target(system, inputs, target)
                types.add(type(value))
                current = (target.get("input_ref"), tuple(target["path"]))
                if current in paths:
                    _fail("Две переменные меняют одно поле", path=target["path"])
                paths.add(current)
            if len(types) != 1:
                _fail("Связанные поля должны иметь одинаковый численный тип")
            spec["type"] = {float: "float", int: "int", bool: "bool"}[types.pop()]
            if spec["type"] == "bool":
                if spec.get("bounds", [0, 1]) != [0, 1] or "step" in spec:
                    _fail("Логический параметр имеет только состояния 0 и 1")
                spec["bounds"] = [0, 1]
            bounds = spec["bounds"]
            if any(not finite_number(v) for v in bounds) or bounds[0] >= bounds[1]:
                _fail("Укажите конечные нижнюю и верхнюю границы")
            step = spec.get("step")
            if step is not None and not finite_number(step):
                _fail("Шаг параметра должен быть конечным числом")
            if spec["type"] == "int":
                if any(int(v) != v for v in bounds) or step is not None and int(step) != step:
                    _fail("Целому параметру нужны целые границы и шаг")
                spec.setdefault("step", 1)
        result.append(spec)
    return result


def quantized_value(spec, value):
    """Вернуть допустимое значение объявленной сетки, не выходя за bounds."""
    if type(value) not in (int, float, bool) or not math.isfinite(value):
        _fail("Предложение поиска должно быть конечным числом")
    low, high = spec["bounds"]
    if not low <= value <= high:
        _fail("Предложение вышло за диапазон переменной", variable=spec["name"])
    if spec["type"] == "bool":
        return bool(round(value))
    step = spec.get("step")
    if step is not None:
        count = math.floor((high - low) / step + 1e-12)
        value = low + min(count, max(0, round((value - low) / step))) * step
    return round(value) if spec["type"] == "int" else float(value)


def variant_definition(system, inputs, variables, values):
    """Построить независимый вариант; неназначенные поля и исходные данные не меняются."""
    if not isinstance(values, dict) or set(values) != {spec["name"] for spec in variables}:
        _fail("Предложение должно содержать все объявленные переменные")

    # JSON-поля независимы даже если автор блокнота использовал один list
    # в нескольких местах: связанные изменения задаются только через targets.
    def copy_fields(value):
        if isinstance(value, dict):
            return {key: copy_fields(item) for key, item in value.items()}
        if isinstance(value, list):
            return [copy_fields(item) for item in value]
        return deepcopy(value)

    definition, snapshots = copy_fields(system), copy_fields(inputs)
    definition.pop("optimization", None)
    used = {}
    for spec in variables:
        value = quantized_value(spec, values[spec["name"]])
        used[spec["name"]] = value
        if spec["kind"] == "parameter":
            for target in spec["targets"]:
                parent, _ = parameter_target(definition, snapshots, target)
                parent[target["path"][-1]] = value
        elif not value:
            for row in definition["observations"]:
                if row["id"] in spec["observation_ids"]:
                    row["instrument_ids"] = [
                        key for key in row["instrument_ids"] if key != spec["component_id"]
                    ]
    return definition, snapshots, used
