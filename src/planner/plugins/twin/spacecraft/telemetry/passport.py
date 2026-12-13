"""L3 spacecraft/svlbi: проверка привязанного паспорта до ресурсов и native SOAP.

Не меняет значения старых конфигураций. Число из паспорта не является
свидетельством физической пригодности или инженерной сертификации.
"""

import math
from typing import NamedTuple

from planner.errors import PlannerError
from planner.physics.units import convert_value
from planner.plugins.parameters import ParameterRegistry

# Только семантически тождественные входы. Масса платформы НЕ присваивается
# soap_payload.spacecraft.mass; запас топлива НЕ подменяется предельной заправкой.
class ParameterBinding(NamedTuple):
    path: tuple[str, ...]
    unit: str
    label: str
    quantity: str


BINDINGS = {
    'solar.array_area': ParameterBinding(('resources', 'solar_array', 'area_m2'), 'm2',
        'Активная площадь солнечных батарей', 'area'),
    'solar.efficiency_bol': ParameterBinding(('resources', 'solar_array', 'efficiency_bol'), '1',
        'КПД фотоэлементов в начале эксплуатации', 'dimensionless'),
    'solar.degradation_fraction': ParameterBinding(('resources', 'solar_array', 'degradation_fraction'), '1',
        'Утрата начального КПД в объявленной модели', 'dimensionless'),
    'battery.capacity': ParameterBinding(('resources', 'battery', 'capacity_ah'), 'A h',
        'Ёмкость аккумулятора как электрический заряд', 'charge'),
    'battery.bus_voltage': ParameterBinding(('resources', 'battery', 'bus_voltage_v'), 'V',
        'Напряжение шины для пересчёта Ah в энергию', 'voltage'),
    'thermal.heat_capacity': ParameterBinding(('resources', 'thermal', 'heat_capacity_j_k'), 'J/K',
        'Тепловая ёмкость выбранного изотермического узла', 'heat_capacity'),
    'thermal.emissivity': ParameterBinding(('resources', 'thermal', 'emissivity'), '1',
        'Излучательная способность радиатора выбранного узла', 'dimensionless'),
    'thermal.radiator_area': ParameterBinding(('resources', 'thermal', 'radiator_area_m2'), 'm2',
        'Площадь радиатора выбранного узла', 'area'),
    'thermal.max_temperature': ParameterBinding(('resources', 'thermal', 'max_temperature_k'), 'K',
        'Верхняя допустимая температура выбранного узла', 'temperature'),
}


def configuration_value(config, path):
    """Отсутствующая модель или поле возвращает None, без подстановки нуля."""
    current = config
    for key in path:
        if not isinstance(current, dict) or key not in current:
            return None
        current = current[key]
    return current


def binding_report(scenario, registry):
    """Сверить единицы и значения перед привязкой; не запускать баланс или SOAP."""
    return _compare(scenario, registry, scenario.config.get("parameter_registry"))


def _compare(scenario, registry, previous=None):
    if scenario.scenario not in {"spacecraft", "svlbi"}:
        raise PlannerError("PARAMETER_PROFILE_MISMATCH", "Этот адаптер привязки относится к КА/КРСДБ")
    if previous is not None:
        old = ParameterRegistry.from_dict(previous)
        if old.configuration_id != registry.configuration_id:
            raise PlannerError("PARAMETER_PROFILE_MISMATCH", "Нельзя молча заменить конфигурацию другим семейством")
    report = []
    for record in registry.parameters:
        binding = BINDINGS.get(record.parameter_id)
        if binding is None:
            report.append({"parameter_id": record.parameter_id, "status": "not_bound",
                           "reason": "Нет тождественного числового входа этой модели"})
            continue
        path, unit = binding.path, binding.unit
        current = configuration_value(scenario.config, path)
        row = {"parameter_id": record.parameter_id, "path": list(path), "model_unit": unit, "model_value": current}
        if current is None:
            report.append({**row, "status": "model_input_missing"})
            continue
        # Общий converter отвергает bool/NaN/Inf и несовместимые размерности.
        try:
            current = convert_value(current, unit, record.unit, field=record.parameter_id)
        except OverflowError as error:
            raise PlannerError("PARAMETER_REGISTRY_INVALID", "Числовой вход модели слишком велик",
                               parameter_id=record.parameter_id) from error
        row["passport_unit"] = record.unit
        bounds = record.parameter_bounds
        if bounds is not None and ((bounds[0] is not None and current < bounds[0])
                                   or (bounds[1] is not None and current > bounds[1])):
            raise PlannerError("PARAMETER_CONFLICT", "Настройка модели вне диапазона паспорта",
                               parameter_id=record.parameter_id, path=list(path))
        if record.allowed_values is not None and current not in record.allowed_values:
            raise PlannerError("PARAMETER_CONFLICT", "Настройка модели отсутствует в допустимом наборе",
                               parameter_id=record.parameter_id, path=list(path))
        if record.value is not None and not math.isclose(current, record.value, rel_tol=1e-12, abs_tol=0.):
            raise PlannerError("PARAMETER_CONFLICT", "Настройка модели отличается от значения паспорта",
                               parameter_id=record.parameter_id, path=list(path))
        status = ("source_unknown" if record.source_kind == "unknown" else
                  "matching_declared_value" if record.value is not None else "value_not_confirmed")
        report.append({**row, "status": status})
    return report


def validate_attached_passport(scenario):
    """Отклонить повреждённую привязку и противоречие новых настроек прежнему паспорту."""
    return checked_passport(scenario)[1]


def checked_passport(scenario):
    """Вернуть проверенные параметры и отчёт для одного расчёта текущей модели."""
    raw = scenario.config.get("parameter_registry")
    binding = scenario.config.get("parameter_registry_binding")
    if raw is None and binding is None:
        return None, None
    if raw is None or not isinstance(binding, dict):
        raise PlannerError("PARAMETER_REGISTRY_CHANGED", "Неполная привязка паспорта параметров")
    registry = ParameterRegistry.from_dict(raw)
    if binding.get("registry_hash") != registry.content_hash:
        raise PlannerError("PARAMETER_REGISTRY_CHANGED", "Паспорт изменился после привязки к эксперименту")
    return registry, _compare(scenario, registry)
