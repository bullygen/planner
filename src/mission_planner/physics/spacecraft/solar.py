"""Электрическая мощность фотоэлементов по падающей на их плоскость радиации.

Используется L3 КА/SVLBI. P = E A η_BOL (1 − d) η_bus. В сценарном допущении
панели постоянно перпендикулярны лучам и незатенены: E равен солнечному потоку.
Расстояние до Солнца здесь не вычисляется; облучённость задаётся явно.
Основание: NASA JPL, Calculating Solar Power in Space; подробности в PHYSICS.md.
Это баланс мощности с заданными КПД, не модель температуры/старения элементов.
"""

import math

from mission_planner.errors import PlannerError


def solar_array_power(irradiance_w_m2, *, area_m2, efficiency_bol,
                      degradation_fraction, bus_efficiency):
    """Вернуть W на шине; d — потерянная доля КПД, 0.30 означает сохранение 70%."""
    inputs = locals()
    if any(type(value) not in (float, int) or not math.isfinite(value)
           for value in inputs.values()):
        raise PlannerError("SOLAR_INPUT_INVALID", "Параметры солнечной батареи должны быть конечными числами")
    if (irradiance_w_m2 < 0 or area_m2 <= 0 or not 0 < efficiency_bol <= 1
            or not 0 <= degradation_fraction <= 1 or not 0 < bus_efficiency <= 1):
        raise PlannerError("SOLAR_INPUT_INVALID", "Нужны E ≥ 0, A > 0, 0 < КПД ≤ 1, 0 ≤ деградация ≤ 1")
    power = irradiance_w_m2 * area_m2 * efficiency_bol * (1 - degradation_fraction) * bus_efficiency
    if not math.isfinite(power):
        raise PlannerError("SOLAR_INPUT_INVALID", "Переполнение мощности солнечной батареи")
    return power
