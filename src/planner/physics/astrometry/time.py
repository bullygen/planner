"""Общий UTC контракт: календарная запись и равномерные SI-интервалы.

Astropy Time/TimeDelta выполняют преобразования по таблице leap seconds;
datetime не используется для измерения научных интервалов.
https://docs.astropy.org/en/stable/time/index.html#time-scales-for-time-deltas
"""

import math
import re
import warnings

from astropy.time import Time
from erfa import ErfaWarning

from planner.errors import PlannerError


def utc_time(value, *, explicit=True):
    """Прочитать ISO UTC с Z/+00:00, сохранив дробные секунды и leap second.

Только адаптер формата с собственной декларацией UTC может передать
explicit=False для строки без суффикса. Иное смещение не угадывается.
"""
    suffix = r"(?:Z|\+00:00)" + ("" if explicit else "?")
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?" + suffix, value):
        raise PlannerError("TIME_INVALID", "Нужна ISO эпоха UTC с Z или +00:00")
    try:
        with warnings.catch_warnings():
            # ERFA сообщает невозможный :60 отдельным warning; не нормализуем
            # такую дату в следующий день. Предупреждения о далёкой эпохе сохраняются.
            warnings.filterwarnings("error", message=".*time is after end of day.*", category=ErfaWarning)
            result = Time(value.removesuffix("+00:00").removesuffix("Z").replace(" ", "T"),
                          format="isot", scale="utc", precision=9)
        if not result.isscalar or not math.isfinite(result.jd):
            raise ValueError("non-finite time")
        return result
    except (ValueError, ErfaWarning) as error:
        raise PlannerError("TIME_INVALID", "Неверная календарная эпоха UTC") from error


def antenna_event_offset(snapshot, timestamp):
    """UTC преобразуется в SI-секунды по Astropy, как часы антенной геометрии."""
    try:
        result = float((utc_time(timestamp) - utc_time(snapshot.epoch_utc)).sec)
    except (ValueError, TypeError, PlannerError) as error:
        raise PlannerError("ANTENNA_EVENT_TIME_INVALID", "Не удалось прочитать время UTC") from error
    if not math.isfinite(result):
        raise PlannerError("ANTENNA_EVENT_TIME_INVALID", "Время должно быть конечным")
    # Устраняем только погрешность преобразования JD при точном целочисленном
    # SI offset; произвольное событие не округляется на сетку планировщика.
    nearest = round(result)
    return float(nearest) if abs(result - nearest) < 1e-8 else result


def datetime_compatible_offset(target, source):
    """Offset in SI seconds for a model whose calendar uses Python datetime.

    Reject intervals crossing a leap second: datetime cannot represent those
    calendars, even though Astropy correctly computes the physical duration.
    """
    from astropy.time import TimeDelta
    target_epoch, source_epoch = utc_time(target.epoch_utc), utc_time(source.epoch_utc)
    offset = float((source_epoch - target_epoch).to_value('sec'))
    intervals = [(target_epoch, source_epoch, offset)]
    for epoch, context in ((target_epoch, target), (source_epoch, source)):
        intervals.append((epoch, epoch + TimeDelta(context.horizon_s, format='sec'), context.horizon_s))
    try:
        compatible = all(abs((right.to_datetime() - left.to_datetime()).total_seconds() - duration) <= 2e-6
                         for left, right, duration in intervals)
    except ValueError:
        compatible = False
    if not compatible:
        raise PlannerError('DATETIME_TIME_SCALE_UNSUPPORTED', 'Календарь datetime не поддерживает переход через leap second')
    return offset
