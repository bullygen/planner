"""Явные единицы результатов L3/L4 и целей L1 для всех сценариев.

Преобразования выполняет Astropy без equivalencies: энергия не становится
зарядом, угол — безразмерной величиной. Имена полей не определяют единицу.
"""

import math
from numbers import Real

from planner.errors import PlannerError


def physical_unit(value):
    """Разобрать явную единицу; Ah — закреплённое обозначение ампер-часа APS."""
    from planner.runtime.engines.dependencies import require_module
    u = require_module('astropy.units', extra='models')
    if not isinstance(value, str) or not value.strip():
        raise PlannerError("UNIT_MISSING", "Нужна явная единица результата или цели", unit=value)
    try:
        unit = u.Unit({"Ah": "A h"}.get(value, value), parse_strict="raise")
        if not isinstance(unit, u.UnitBase) or not math.isfinite(unit.scale) or unit.scale <= 0:
            raise ValueError("Нужна линейная единица с положительным конечным масштабом")
        return unit
    except (ValueError, TypeError) as error:
        raise PlannerError("UNIT_INVALID", "Неизвестная или неподдерживаемая единица", unit=value) from error


def metric_converter(source_unit, target_unit, *, field):
    """Разобрать единицы один раз для потока отсчётов; возвращать конечные скаляры."""
    from planner.runtime.engines.dependencies import require_module
    u = require_module('astropy.units', extra='models')
    source, target = physical_unit(source_unit), physical_unit(target_unit)
    try:
        # None отключает в том числе equivalencies, включённые сторонним plugin глобально.
        converter = source.get_converter(target, equivalencies=None)
    except u.UnitConversionError as error:
        raise PlannerError("UNIT_INCOMPATIBLE", "Единицы метрики и цели несовместимы",
                           field=field, source_unit=source_unit, target_unit=target_unit) from error
    def convert(value):
        """Ни NaN, ни bool не должны исчезнуть при min/max по телеметрии."""
        if isinstance(value, bool) or not isinstance(value, Real) or not math.isfinite(value):
            raise PlannerError("METRIC_VALUE_INVALID", "Нужна конечная числовая метрика", field=field)
        result = float(converter(value))
        if not math.isfinite(result):
            raise PlannerError("METRIC_VALUE_INVALID", "Преобразование метрики дало неконечное значение", field=field)
        return result
    return convert


def convert_value(value, source_unit, target_unit, *, field):
    """Перевести конечный скаляр между совместимыми единицами без смены модели."""
    return metric_converter(source_unit, target_unit, field=field)(value)


def converted_values(values, source_unit, target_unit, *, field):
    """Преобразовать поток за один проход и O(1) памяти, без списка отсчётов.

Пустой поток не объявляет наличие измерения: единица проверяется при первом
отсчёте. Конфигурация целевой единицы отдельно проверяется до вычислений.
"""
    converter = None
    for value in values:
        if converter is None:
            converter = metric_converter(source_unit, target_unit, field=field)
        yield converter(value)
