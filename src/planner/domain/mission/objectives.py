"""Контракт целей L1, общий для поиска и обучения.

Единица выхода приходит от вычислившего его plugin. Конфигурация L1 задаёт
единицу представления, но не подменяет отсутствующую декларацию результата.
"""

from planner.errors import PlannerError
from planner.physics.units import convert_value, physical_unit


def objective_units(scenario, *, script=None):
    """Проверить декларации до вычислений и вернуть единицы по уникальным именам."""
    specs = scenario.config.get("objectives", [])
    if not isinstance(specs, list):
        raise PlannerError("OBJECTIVE_INVALID", "objectives должен быть списком")
    units = {}
    for spec in specs:
        if (not isinstance(spec, dict) or
                any(not isinstance(spec.get(key), str) or not spec[key].strip() for key in ("name", "metric")) or
                spec.get("source") not in ("science", "planning", "execution", "robustness", "telemetry", "script") or
                spec.get("direction") not in ("min", "max") or spec["name"] in units):
            raise PlannerError("OBJECTIVE_INVALID", "Нужны уникальное имя, метрика, источник и направление min/max")
        if spec["source"] == "telemetry" and spec.get("reduction") not in ("min", "max"):
            raise PlannerError("OBJECTIVE_INVALID", "Для telemetry задайте reduction min/max")
        if script is not None and (spec["source"] == "script") != script:
            raise PlannerError("OBJECTIVE_INVALID", "Критерии script требуют функцию score в оптимизаторе L1")
        if "bound" in spec and (spec["source"] != "robustness" or spec["bound"] not in ("lower", "upper")):
            raise PlannerError("OBJECTIVE_INVALID", "Граница интервала robustness: lower или upper")
        physical_unit(spec.get("unit"))
        units[spec["name"]] = spec["unit"]
    return units


def script_evaluation(evaluation, units, scores):
    """Проверить критерии скрипта L1, сохранив исходную оценку L2–L4."""
    from planner.runtime.engines.dependencies import require_module
    values = {}
    if scores is not None:
        if not isinstance(scores, dict) or scores.keys() - units.keys():
            raise PlannerError("OBJECTIVE_INVALID", "Верните словарь по именам объявленных критериев")
        quantity = require_module("astropy.units", extra="models").Quantity
        for name, target in units.items():
            if name not in scores:
                raise PlannerError("OBJECTIVE_UNAVAILABLE", "Скрипт не вернул критерий", objective=name)
            item = scores[name]
            if isinstance(item, quantity):
                item = item.value, str(item.unit) or "1"
            if not isinstance(item, tuple) or len(item) != 2:
                raise PlannerError("OBJECTIVE_INVALID", "Укажите Quantity или пару (число, единица)", objective=name)
            values[name] = convert_value(*item, target, field=name)
    return type(evaluation)(**(evaluation.get() | dict(feasible=scores is not None, objectives=values,
                                                       objective_units=units, objective_uncertainty={})))


def checked_evaluation(evaluation, scenario):
    """Проверить ответ любого evaluator и привести его цели к контракту запроса L1."""
    units = objective_units(scenario)
    if not evaluation.feasible:
        return evaluation
    values = {}
    uncertainty = dict(evaluation.objective_uncertainty)
    for name, unit in units.items():
        if name not in evaluation.objectives:
            raise PlannerError("OBJECTIVE_UNAVAILABLE", "Evaluator не вернул требуемую цель", objective=name)
        values[name] = convert_value(evaluation.objectives[name], evaluation.objective_units.get(name), unit, field=name)
        if name in uncertainty and evaluation.objective_units[name] != unit:
            interval = uncertainty[name]
            if not isinstance(interval, list) or len(interval) != 2:
                raise PlannerError("OBJECTIVE_UNCERTAINTY_INVALID", "Преобразование поддерживает двухэлементный интервал цели",
                                   objective=name)
            uncertainty[name] = [convert_value(value, evaluation.objective_units[name], unit, field=name) for value in interval]
    if evaluation.objectives == values and evaluation.objective_units == units:
        return evaluation
    # Новый контейнер для малого вектора; большие science/telemetry не клонируем.
    # Public MSB get() возвращает поля без сериализации вложенных массивов.
    return type(evaluation)(**(evaluation.get() | {"objectives": values, "objective_units": units,
                                                 "objective_uncertainty": uncertainty}))
