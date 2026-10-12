"""L2/L3 antennaarray: учёт завершённых перенаведений, без модели износа КА.

Длинным считается завершённое acquisition с суммой путей обеих осей >=
заданного станцией порога. Settle, tracking и отдельное торможение события
не являются новыми перенаведениями. Без порога результат неизвестен (None).
Это определение счётчика, а не инженерный закон или оценка ресурса механики.
"""

import math

from mission_planner.errors import PlannerError


def long_slew_threshold(station):
    """Прочитать явный порог; не назначать станции универсальное значение."""
    if "long_slew_threshold_deg" not in station:
        return None
    value = station["long_slew_threshold_deg"]
    if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
        raise PlannerError("LONG_SLEW_CONFIGURATION_INVALID", "long_slew_threshold_deg должен быть конечным положительным углом")
    return value


def long_slew_count(station, state, *, initial=False):
    """Проверить целый накопленный счётчик и наличие его определения."""
    threshold = long_slew_threshold(station)
    value = state.get("long_slew_count", 0 if initial and threshold is not None else None)
    if threshold is None:
        if value is not None:
            raise PlannerError("LONG_SLEW_CONFIGURATION_INVALID", "Для счётчика длинных перенаведений нужен long_slew_threshold_deg")
    elif type(value) is not int or value < 0:
        raise PlannerError("LONG_SLEW_STATE_INVALID", "long_slew_count должен быть неотрицательным целым; старое состояние требует пересчёта")
    return value


def completed_long_slew_count(station, state, movement, *, elapsed_s=None):
    """Считать acquisition ровно один раз, включая снимок на его границе."""
    count = long_slew_count(station, state)
    if count is None:
        return None
    complete = elapsed_s is None or elapsed_s >= movement["acquisition_s"]
    return count + int(complete and movement["angular_path_deg"] >= long_slew_threshold(station))


def count_to_gds(count):
    """GDS хранит doubles: запрещена незаметная потеря целочисленной точности."""
    if count is None:
        return -1.
    try:
        value = float(count)
        if not math.isfinite(value) or int(value) != count:
            raise ValueError("precision")
    except (OverflowError, ValueError) as error:
        raise PlannerError("ANTENNA_STATE_PRECISION", "Счётчик не представим точно в числовом состоянии GDS") from error
    return value
