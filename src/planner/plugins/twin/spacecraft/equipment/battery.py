"""L3 spacecraft/svlbi: проверка электрических входов и области паспортной ёмкости.

Предел 70 Ah сохраняется только для конфигураций без явного паспорта.
Паспорт допускает иной модельный размер, не удостоверяя реальную аппаратуру.
"""

import math

from planner.errors import PlannerError
from planner.physics.units import convert_value
from planner.plugins.parameters import ParameterRegistry
from planner.plugins.twin.spacecraft.telemetry.units import BATTERY
from planner.ports.schema import finite_number


def validate_battery(scenario, *, registry=None):
    """Проверить токовую шину, КПД, начальный заряд и hard bounds до SOAP."""
    resources = scenario.config.get("resources")
    if not isinstance(resources, dict):
        raise PlannerError("PHYSICAL_INPUT_MISSING", "Нужна ресурсная конфигурация")
    battery = resources.get("battery")
    if not isinstance(battery, dict):
        raise PlannerError("PHYSICAL_INPUT_MISSING", "Нужны явные параметры аккумулятора")
    # Порядок диагностики L3 независим от расположения полей в форме.
    for field in ("capacity_ah", "initial_charge_ah", "critical_ah", "reserve_ah",
                  "bus_voltage_v", "charge_efficiency", "discharge_efficiency"):
        if not finite_number(battery.get(field)):
            raise PlannerError("BATTERY_INVALID", "Нужно конечное числовое поле аккумулятора", field=field)
    capacity = battery["capacity_ah"]
    if (any(not rule.accepts(battery[key]) for key, rule in BATTERY.items())
            or not battery["critical_ah"] <= battery["reserve_ah"] <= capacity
            or battery["initial_charge_ah"] > capacity):
        raise PlannerError("BATTERY_INVALID", "Неверные пределы, начальный заряд, напряжение или КПД АКБ")
    if registry is None and (raw := scenario.config.get("parameter_registry")) is not None:
        registry = ParameterRegistry.from_dict(raw)
    record = registry and next((r for r in registry.parameters if r.parameter_id == "battery.capacity"), None)
    declared = (record is not None and record.source_kind != "unknown"
                and (record.value is not None or record.parameter_bounds is not None))
    if not declared and capacity > 70 and scenario.scenario in {"spacecraft", "svlbi"}:
        raise PlannerError("BATTERY_INVALID", "Ёмкость выше 70 Ah требует явного паспорта конфигурации")
    if declared:
        value = convert_value(capacity, BATTERY["capacity_ah"].unit, record.unit, field="battery.capacity")
        if record.value is not None and not math.isclose(value, record.value, rel_tol=1e-12, abs_tol=0):
            raise PlannerError("PARAMETER_CONFLICT", "Ёмкость АКБ не соответствует паспорту")
        bounds = record.parameter_bounds
        if bounds and ((bounds[0] is not None and value < bounds[0]) or (bounds[1] is not None and value > bounds[1])):
            raise PlannerError("PARAMETER_CONFLICT", "Ёмкость АКБ вне паспортного диапазона")
    return battery
