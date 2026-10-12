"""L3 spacecraft/svlbi: входы однозвенной тепловой модели до запуска SOAP.

Пределы относятся к выбранному узлу, а не ко всей температурной карте КА.
Этот контракт не нужен антенному twin и не подтверждает калибровку модели.
"""

import math

from mission_planner.errors import PlannerError


def validate_thermal(scenario):
    """Не давать NaN/нефизическим коэффициентам скрыть температурное нарушение."""
    thermal = scenario.config.get("resources", {}).get("thermal")
    if thermal is None:
        if not scenario.sandbox:
            raise PlannerError("PHYSICAL_INPUT_MISSING", "Production требует входов тепловой модели")
        return None
    fields = ("initial_temperature_k", "min_temperature_k", "max_temperature_k",
              "sink_temperature_k", "heat_capacity_j_k", "emissivity", "radiator_area_m2",
              "external_heat_w", "electrical_heat_fraction", "tolerance_k", "max_step_s")
    if not isinstance(thermal, dict):
        raise PlannerError("THERMAL_INPUT_INVALID", "thermal должен содержать параметры теплового узла")
    for field in fields:
        value = thermal.get(field)
        if type(value) not in (int, float) or not math.isfinite(value):
            raise PlannerError("THERMAL_INPUT_INVALID", "Нужен конечный числовой параметр тепловой модели", field=field)
    for field in ("initial_temperature_k", "min_temperature_k", "max_temperature_k",
                  "heat_capacity_j_k", "tolerance_k", "max_step_s"):
        if thermal[field] <= 0:
            raise PlannerError("THERMAL_INPUT_INVALID", "Параметр должен быть положительным", field=field)
    for field in ("sink_temperature_k", "radiator_area_m2"):
        if thermal[field] < 0:
            raise PlannerError("THERMAL_INPUT_INVALID", "Параметр не может быть отрицательным", field=field)
    for field in ("emissivity", "electrical_heat_fraction"):
        if not 0 <= thermal[field] <= 1:
            raise PlannerError("THERMAL_INPUT_INVALID", "Доля должна лежать от 0 до 1", field=field)
    if thermal["min_temperature_k"] > thermal["max_temperature_k"]:
        raise PlannerError("THERMAL_INPUT_INVALID", "Минимальная температура не превышает максимальную")
    # Начальная температура вне рабочего диапазона — физическое нарушение,
    # а не ошибка формата. Сохраняем её для отчёта L3 о начальном состоянии.
    return thermal
