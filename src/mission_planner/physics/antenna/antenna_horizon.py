"""Горизонт наземной станции: antennaarray L2/L3 и svlbi L2/L4.

Это геометрия наблюдения, без ресурсной модели КА. Сферическая граница
условна на заданный предел скорости направления; вывод и источники находятся
в docs/scenarios/antenna/ANTENNA_HORIZON.md. Не моделирует рефракцию или ошибку карты препятствий.
"""

from bisect import bisect_left, bisect_right
import math

from mission_planner.errors import PlannerError


def horizon_mask(station):
    """Проверить кусочно-линейную периодическую маску до вычисления геометрии."""
    minimum = station.get("min_elevation_deg")
    mask = station.get("horizon_mask_deg", [])
    if (type(minimum) not in (int, float) or not math.isfinite(minimum)
            or not -90 <= minimum <= 90):
        raise PlannerError("HORIZON_MASK_INVALID", "min_elevation_deg должен лежать в [-90, 90]°")
    if not isinstance(mask, (list, tuple)):
        raise PlannerError("HORIZON_MASK_INVALID", "Маска — список пар [азимут, высота] в градусах")
    if not mask:
        return minimum, (), ()
    if (len(mask) < 2 or any(not isinstance(row, (list, tuple)) or len(row) != 2
            or any(type(v) not in (int, float) or not math.isfinite(v) for v in row)
            or not -90 <= row[1] <= 90 for row in mask)
            or mask[0][0] != 0 or mask[-1][0] != 360 or mask[0][1] != mask[-1][1]
            or any(b[0] <= a[0] for a, b in zip(mask, mask[1:]))):
        raise PlannerError("HORIZON_MASK_INVALID", "Нужны возрастающие азимуты от 0 до 360°, одинаковые крайние высоты в [-90, 90]°")
    return minimum, tuple(row[0] for row in mask), tuple(row[1] for row in mask)


def _height(azimuth, knots, heights):
    """Линейная интерполяция внутри проверенного [0, 360]."""
    index = min(bisect_right(knots, azimuth) - 1, len(knots) - 2)
    fraction = (azimuth - knots[index]) / (knots[index + 1] - knots[index])
    return heights[index] * (1 - fraction) + heights[index + 1] * fraction


def _arc_max(lower, upper, knots, heights):
    """Максимум линейных сегментов достигается на краях дуги либо узлах."""
    maximum = max(_height(lower, knots, heights), _height(upper, knots, heights))
    for index in range(bisect_left(knots, lower), bisect_right(knots, upper)):
        maximum = max(maximum, heights[index])
    return maximum


def cap_margin(az_deg, el_deg, radius_deg, minimum, knots, heights):
    """Нижняя оценка просвета над маской для сферической шапки.

    Закон синусов: sin(полуширина азимута) = sin(радиус) / cos(высота).
    Шапка, достигающая полюса, охватывает все азимуты; сингулярности нет.
    """
    if knots:
        if radius_deg >= 90 - abs(el_deg):
            obstacle = max(heights)
        else:
            half_width = math.degrees(math.asin(min(1., math.sin(math.radians(radius_deg))
                                                      / math.cos(math.radians(el_deg)))))
            azimuth = az_deg % 360
            lower, upper = azimuth - half_width, azimuth + half_width
            arcs = ([(0., upper), (lower + 360, 360.)] if lower < 0 else
                    [(lower, 360.), (0., upper - 360)] if upper > 360 else [(lower, upper)])
            obstacle = max(_arc_max(a, b, knots, heights) for a, b in arcs)
        minimum = max(minimum, obstacle)
    return max(-90., el_deg - radius_deg) - minimum
