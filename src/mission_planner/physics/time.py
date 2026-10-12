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

from mission_planner.errors import PlannerError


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
