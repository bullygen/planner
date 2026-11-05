"""L3 spacecraft/svlbi: проверка электрических входов и области паспортной ёмкости.

Прежний предел 70 Ah сохраняется только для конфигураций без явного паспорта.
Паспорт допускает иной модельный размер, не удостоверяя реальную аппаратуру.
"""

import math

from mission_planner.errors import PlannerError
from mission_planner.physics.units import convert_value
from mission_planner.plugins.parameters import ParameterRegistry


def validate_battery(scenario):
    """Проверить токовую шину, КПД, начальный заряд и hard bounds до SOAP."""
    resources = scenario.config.get("resources")
    if not isinstance(resources, dict):
        raise PlannerError("PHYSICAL_INPUT_MISSING", "Нужна ресурсная конфигурация")
    battery = resources.get("battery")
    fields = ("capacity_ah", "initial_charge_ah", "critical_ah", "reserve_ah", "bus_voltage_v",
              "charge_efficiency", "discharge_efficiency")
    if not isinstance(battery, dict):
        raise PlannerError("PHYSICAL_INPUT_MISSING", "Нужны явные параметры аккумулятора")
    for field in fields:
        value = battery.get(field)
        try:
            valid = type(value) in (int, float) and math.isfinite(value)
        except OverflowError:
            valid = False
        if not valid:
            raise PlannerError("BATTERY_INVALID", "Нужно конечное числовое поле аккумулятора", field=field)
    capacity = battery["capacity_ah"]
    if (capacity <= 0 or not 0 <= battery["critical_ah"] <= battery["reserve_ah"] <= capacity
            or not 0 <= battery["initial_charge_ah"] <= capacity or battery["bus_voltage_v"] <= 0
            or not 0 < battery["charge_efficiency"] <= 1 or not 0 < battery["discharge_efficiency"] <= 1):
        raise PlannerError("BATTERY_INVALID", "Неверные пределы, начальный заряд, напряжение или КПД АКБ")
    raw = scenario.config.get("parameter_registry")
    record = None
    if raw is not None:
        registry = ParameterRegistry.from_dict(raw)
        record = next((r for r in registry.parameters if r.parameter_id == "battery.capacity"), None)
    declared = (record is not None and record.source_kind != "unknown"
                and (record.value is not None or record.parameter_bounds is not None))
    if not declared and capacity > 70 and scenario.scenario in {"spacecraft", "svlbi"}:
        raise PlannerError("BATTERY_INVALID", "Ёмкость выше legacy 70 Ah требует явного паспорта конфигурации")
    if declared:
        value = convert_value(capacity, "A h", record.unit, field="battery.capacity")
        if record.value is not None and not math.isclose(value, record.value, rel_tol=1e-12, abs_tol=0):
            raise PlannerError("PARAMETER_CONFLICT", "Ёмкость АКБ не соответствует паспорту")
        bounds = record.parameter_bounds
        if bounds and ((bounds[0] is not None and value < bounds[0]) or (bounds[1] is not None and value > bounds[1])):
            raise PlannerError("PARAMETER_CONFLICT", "Ёмкость АКБ вне паспортного диапазона")
    return battery
