"""Объявленные изменения исходного состава и входов для поиска L1.

Переменные меняют только существующие численные поля или участие заранее
описанного прибора. Критерии сравнения, код моделей и имена входов неизменны.
"""

import math
from copy import deepcopy

from mission_planner.errors import PlannerError

DESIGN_SCENARIO = "system-design"
DESIGN_KEY = "system_design"
PARAMETER_POLICY = {
    "system_prefixes": [["observations"], ["transfers"], ["mounts"], ["horizon_s"]],
    "input_prefixes": [["scenario", "config"], ["scenario", "horizon_s"], ["data"]],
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
    "profile_path": ["scenario", "profile"],
    "module_roles": ["twin", "observation", "science"],
}


def _fail(message, **details):
    raise PlannerError("SYSTEM_DESIGN_INVALID", message, **details)


def path_value(root, path):
    """Прочитать существующий путь словаря/списка без исполнения строк как кода."""
    if not isinstance(path, list) or not path:
        _fail("У параметра должен быть непустой путь")
    value = root
    for part in path:
        if (
            isinstance(value, dict)
            and isinstance(part, str)
            and part in value
            or isinstance(value, list)
            and type(part) is int
            and 0 <= part < len(value)
        ):
            value = value[part]
        else:
            _fail("Путь параметра не существует", path=path)
    return value


def assign_value(root, path, value):
    """Изменить ровно существующее поле; новые структуры по пути не создаются."""
    path_value(root, path)
    parent = path_value(root, path[:-1]) if len(path) > 1 else root
    parent[path[-1]] = value


def parameter_target(system, inputs, target):
    """Разрешить поле программы или физического входа, исключив настройки оценки."""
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
        profile = root.get("scenario", {}).get("profile", {})
        index = path.index(PARAMETER_POLICY["module_field"])
        physical = {profile.get(role) for role in PARAMETER_POLICY["module_roles"]} - {None, ""}
        allowed = allowed and len(path) > index + 2 and path[index + 1] in physical
    if not allowed or any(isinstance(part, str) and part in PARAMETER_POLICY["protected"] for part in path):
        _fail("Это поле не является изменяемым параметром данного опыта", path=path)
    value = path_value(root, path)
    if type(value) not in (int, float, bool) or not math.isfinite(value):
        _fail("Параметр должен быть известным конечным числом или логическим значением", path=path)
    return root, value


def normalize_variables(system, inputs, variables):
    """Проверить диапазоны, типы и непересекающиеся назначения перед поиском."""
    if not isinstance(variables, list) or not variables:
        _fail("Объявите хотя бы одну переменную поиска")
    result, names, paths, participants = [], set(), [], set()
    observations = {row["id"]: row for row in system["observations"]}
    for raw in variables:
        if not isinstance(raw, dict) or set(raw) - {
            "name",
            "kind",
            "bounds",
            "step",
            "targets",
            "component_id",
            "observation_ids",
        }:
            _fail("Неизвестные поля переменной поиска")
        spec = deepcopy(raw)
        name, kind = spec.get("name"), spec.get("kind", "parameter")
        if not isinstance(name, str) or not name.strip() or name in names:
            _fail("Имена переменных должны быть разными и непустыми")
        names.add(name)
        spec["kind"] = kind
        if kind == "participant":
            if "targets" in spec or "step" in spec or spec.get("bounds", [0, 1]) != [0, 1]:
                _fail("Выбор участника имеет только два состояния: 0 и 1")
            component = spec.get("component_id")
            ids = spec.get(
                "observation_ids",
                [key for key, row in observations.items() if component in row["instrument_ids"]],
            )
            if (
                not isinstance(component, str)
                or not isinstance(ids, list)
                or not ids
                or any(not isinstance(key, str) for key in ids)
                or len(ids) != len(set(ids))
                or any(
                    key not in observations or component not in observations[key]["instrument_ids"]
                    for key in ids
                )
            ):
                _fail("Выбирать можно участника, уже объявленного в указанных наблюдениях")
            for identity in ids:
                pair = identity, component
                if pair in participants:
                    _fail("Две переменные меняют одного участника одного наблюдения")
                participants.add(pair)
            spec.update(type="bool", bounds=[0, 1], observation_ids=ids)
        elif kind == "parameter":
            if "component_id" in spec or "observation_ids" in spec:
                _fail("Численный параметр задаётся через targets")
            targets = spec.get("targets")
            if not isinstance(targets, list) or not targets:
                _fail("У переменной должен быть хотя бы один параметр")
            types = set()
            for target in targets:
                _, value = parameter_target(system, inputs, target)
                types.add(type(value))
                current = (target.get("input_ref"), tuple(target["path"]))
                if current in paths:
                    _fail("Две переменные меняют одно поле", path=target["path"])
                paths.append(current)
            if len(types) != 1:
                _fail("Связанные поля должны иметь одинаковый численный тип")
            spec["type"] = {float: "float", int: "int", bool: "bool"}[types.pop()]
            if spec["type"] == "bool":
                if spec.get("bounds", [0, 1]) != [0, 1] or "step" in spec:
                    _fail("Логический параметр имеет только состояния 0 и 1")
                spec["bounds"] = [0, 1]
            bounds = spec.get("bounds")
            if (
                not isinstance(bounds, list)
                or len(bounds) != 2
                or any(type(v) not in (int, float) or not math.isfinite(v) for v in bounds)
                or bounds[0] >= bounds[1]
            ):
                _fail("Укажите конечные нижнюю и верхнюю границы")
            step = spec.get("step")
            if step is not None and (type(step) not in (int, float) or not math.isfinite(step) or step <= 0):
                _fail("Шаг параметра должен быть положительным конечным числом")
            if spec["type"] == "int":
                if any(int(v) != v for v in bounds) or step is not None and int(step) != step:
                    _fail("Целому параметру нужны целые границы и шаг")
                spec.setdefault("step", 1)
        else:
            _fail("Неизвестный вид переменной", kind=kind)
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
                root, _ = parameter_target(definition, snapshots, target)
                assign_value(root, target["path"], value)
        elif not value:
            for row in definition["observations"]:
                if row["id"] in spec["observation_ids"]:
                    row["instrument_ids"] = [
                        key for key in row["instrument_ids"] if key != spec["component_id"]
                    ]
    return definition, snapshots, used
