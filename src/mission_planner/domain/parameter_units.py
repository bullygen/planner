"""Единицы случайных входов из контрактов выбранных L3/L4 плагинов.

Общий код не знает ни АКБ, ни приводов антенны. Обозначения и пути объявляет
модуль, использующий параметр; конфигурация распределения задаёт свои единицы.
"""

import math
from numbers import Real

import numpy as np

from mission_planner.errors import PlannerError
from mission_planner.physics.statistics.statistics import covariance_matrix
from mission_planner.physics.units import convert_value, physical_unit


def matched_unit(path, declarations):
    """Сопоставить полный путь; * заменяет ровно один ключ или индекс."""
    matches = []
    for pattern, unit in declarations.items():
        keys = pattern.split(".")
        if len(keys) == len(path) and all(key == "*" or key == str(actual) for key, actual in zip(keys, path)):
            matches.append(unit)
    if len(set(matches)) > 1:
        raise PlannerError("PARAMETER_UNIT_CONFLICT", "Плагин объявил разные единицы одного входа", path=path)
    return matches[0] if matches else None


def configuration_unit(scenario, registry, path):
    """Получить единицу существующего числового входа; запрещены guesses и override из JSON."""
    value = scenario.config
    try:
        for key in path:
            value = value[key]
    except (KeyError, IndexError, TypeError) as error:
        raise PlannerError("PARAMETER_PATH_INVALID", "Случайный параметр должен менять существующий вход", path=path) from error
    if isinstance(value, bool) or not isinstance(value, Real) or not math.isfinite(value):
        raise PlannerError("PARAMETER_PATH_INVALID", "Случайный параметр должен указывать конечный числовой скаляр", path=path)
    declared = []
    for kind in ("twin", "observation", "science"):
        if kind != "twin" and not getattr(scenario.profile, kind):
            continue
        engine = registry.resolve(kind, scenario)
        reader = getattr(engine, "configuration_unit", None)
        if callable(reader):
            unit = reader(path, scenario)
            if unit is not None:
                physical_unit(unit)
                declared.append(unit)
    if not declared:
        raise PlannerError("PARAMETER_UNIT_UNDECLARED", "Выбранные плагины не объявили единицу входа", path=path)
    for unit in declared[1:]:
        if convert_value(1., unit, declared[0], field=str(path)) != 1.:
            raise PlannerError("PARAMETER_UNIT_CONFLICT", "Плагины используют разные числовые единицы одного входа", path=path)
    return declared[0]


def prepare_parameters(configuration, scenario, registry):
    """Перевести mean и полную covariance в единицы модели: C' = D C D^T.

Возвращаем O(n) описание преобразования вместо второй JSON-копии матрицы.
Конфигурация пользователя не изменяется; выборка производится после перевода.
"""
    parameters = configuration.get("parameters", [])
    if not parameters:
        return [], None, []
    prepared, transforms, scales = [], [], []
    seen = set()
    for parameter in parameters:
        path = parameter.get("path")
        if (not isinstance(path, list) or not path or
                any(type(key) not in (str, int) or (isinstance(key, int) and key < 0) for key in path) or
                tuple(path) in seen):
            raise PlannerError("PARAMETER_PATH_INVALID", "Нужны уникальные пути из ключей и неотрицательных индексов", path=path)
        seen.add(tuple(path))
        unit = configuration_unit(scenario, registry, path)
        scale = convert_value(1., parameter.get("unit"), unit, field=str(path))
        if scale <= 0:
            raise PlannerError("UNIT_INVALID", "Преобразование случайного входа требует положительного масштаба", path=path)
        mean = convert_value(parameter.get("mean"), parameter.get("unit"), unit, field=str(path))
        prepared.append({"path": list(path), "mean": mean, "unit": unit})
        transforms.append({"path": list(path), "input_unit": parameter["unit"], "model_unit": unit,
                           "scale": scale, "input_mean": parameter["mean"], "model_mean": mean})
        scales.append(scale)
    covariance = np.array(configuration["parameter_covariance"], dtype=float, copy=True)
    covariance_matrix(covariance, size=len(prepared))
    factors = np.asarray(scales)
    try:
        with np.errstate(over="raise", invalid="raise", under="raise"):
            covariance *= factors[:, None]
            covariance *= factors[None, :]
    except FloatingPointError as error:
        raise PlannerError("COVARIANCE_INVALID", "Преобразованная covariance выходит за числовой диапазон") from error
    covariance_matrix(covariance, size=len(prepared))
    return prepared, covariance, transforms
