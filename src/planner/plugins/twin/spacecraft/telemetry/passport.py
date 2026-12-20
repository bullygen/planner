"""L3 spacecraft/svlbi: проверка привязанного паспорта до ресурсов и native SOAP.

Не меняет значения старых конфигураций. Число из паспорта не является
свидетельством физической пригодности или инженерной сертификации.
"""

import math
from typing import NamedTuple

from planner.errors import PlannerError
from planner.physics.units import convert_value
from planner.plugins.parameters import ParameterRegistry
from planner.plugins.twin.spacecraft.telemetry.units import RESOURCE_INPUTS

# Только семантически тождественные входы. Масса платформы НЕ присваивается
# soap_payload.spacecraft.mass; запас топлива НЕ подменяется предельной заправкой.
class ParameterBinding(NamedTuple):
    path: tuple[str, ...]
    unit: str
    label: str
    quantity: str


BINDINGS = {}
for group, fields in RESOURCE_INPUTS.items():
    for key, field in fields.items():
        if field.passport:
            parameter_id, label, quantity = field.passport
            BINDINGS[parameter_id] = ParameterBinding(('resources', group, key), field.unit, label, quantity)


def configuration_value(config, path):
    """Отсутствующая модель или поле возвращает None, без подстановки нуля."""
    current = config
    for key in path:
        if not isinstance(current, dict) or key not in current:
            return None
        current = current[key]
    return current


def validate_binding(snapshot, registry, previous=None):
    """Сверить численные входы с паспортом без копирования его строк."""
    if snapshot.domain not in {"spacecraft", "svlbi"}:
        raise PlannerError("PARAMETER_PROFILE_MISMATCH", "Этот адаптер привязки относится к КА/КРСДБ")
    if previous is not None:
        old = ParameterRegistry.from_dict(previous)
        if old.configuration_id != registry.configuration_id:
            raise PlannerError("PARAMETER_PROFILE_MISMATCH", "Нельзя молча заменить конфигурацию другим семейством")
    for record in registry.parameters:
        binding = BINDINGS.get(record.parameter_id)
        if binding is None:
            continue
        path, unit = binding.path, binding.unit
        current = configuration_value(snapshot.config, path)
        if current is None:
            continue
        # Общий converter отвергает bool/NaN/Inf и несовместимые размерности.
        try:
            current = convert_value(current, unit, record.unit, field=record.parameter_id)
        except OverflowError as error:
            raise PlannerError("PARAMETER_REGISTRY_INVALID", "Числовой вход модели слишком велик",
                               parameter_id=record.parameter_id) from error
        conflict = {"parameter_id": record.parameter_id, "path": list(path)}
        bounds = record.parameter_bounds
        if bounds is not None and ((bounds[0] is not None and current < bounds[0])
                                   or (bounds[1] is not None and current > bounds[1])):
            raise PlannerError("PARAMETER_CONFLICT", "Настройка модели вне диапазона паспорта", **conflict)
        if record.allowed_values is not None and current not in record.allowed_values:
            raise PlannerError("PARAMETER_CONFLICT", "Настройка модели отсутствует в допустимом наборе", **conflict)
        if record.value is not None and not math.isclose(current, record.value, rel_tol=1e-12, abs_tol=0.):
            raise PlannerError("PARAMETER_CONFLICT", "Настройка модели отличается от значения паспорта", **conflict)


def checked_passport(snapshot):
    """Вернуть проверенные параметры для одного расчёта текущей модели."""
    raw = snapshot.config.get("parameter_registry")
    binding = snapshot.config.get("parameter_registry_binding")
    if raw is None and binding is None:
        return None
    if raw is None or not isinstance(binding, dict):
        raise PlannerError("PARAMETER_REGISTRY_CHANGED", "Неполная привязка паспорта параметров")
    registry = ParameterRegistry.from_dict(raw)
    if binding.get("registry_hash") != registry.content_hash:
        raise PlannerError("PARAMETER_REGISTRY_CHANGED", "Паспорт изменился после привязки к эксперименту")
    validate_binding(snapshot, registry)
    return registry
