"""Параметры научных измерений КА."""

from planner.errors import PlannerError


def measured_value(registry, name, unit, unavailable=None, **identity):
    """Отсутствующее значение неизвестно. Ошибки единиц и прочие отказы сохраняются."""
    try:
        return registry.get(name).require_value(unit)
    except PlannerError as error:
        if error.symbol not in {'PARAMETER_NOT_FOUND', 'PARAMETER_VALUE_UNKNOWN', 'PARAMETER_SOURCE_UNKNOWN'}:
            raise
        if unavailable is not None:
            unavailable.append(identity | {'reason': error.code} if identity else {'parameter_id': name, 'reason': error.code})
        return None
