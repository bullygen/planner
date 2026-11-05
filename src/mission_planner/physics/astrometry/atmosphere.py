"""Wet mapping Niell и covariance Колмогорова в приближении frozen flow.

Niell (1996), таблица 3; сверено с ESA Navipedia/Orekit. Turbulence: приложение A
VLBI2010, (A-1)–(A-3). Предполагается постоянный Cn до H, прямые лучи и
перенос неизменного поля ветром. Cn, H и ветер — обязательные входы.
"""

import math

import numpy as np
from numpy.polynomial.legendre import leggauss
from scipy.spatial.distance import cdist

from mission_planner.errors import PlannerError

from mission_planner.physics.statistics.statistics import covariance_matrix

# Числовые коэффициенты опубликованной NMF wet latitude table.
NIELL_LAT = np.array([15, 30, 45, 60, 75], dtype=float)
NIELL_WET = np.array([
    [5.8021897e-4, 5.6794847e-4, 5.8118019e-4, 5.9727542e-4, 6.1641693e-4],
    [1.4275268e-3, 1.5138625e-3, 1.4572752e-3, 1.5007428e-3, 1.7599082e-3],
    [4.3472961e-2, 4.6729510e-2, 4.3908931e-2, 4.4626982e-2, 5.4736038e-2],
])


def niell_wet(latitude_rad: float, elevation_rad: float) -> float:
    """Wet mapping = 1 в зените; коэффициенты линейно интерполируются по |latitude|."""
    if not 0 < elevation_rad <= math.pi / 2 + 1e-12:
        raise PlannerError("ELEVATION_LIMIT", "Mapping требует положительную высоту")
    a, b, c = [np.interp(abs(math.degrees(latitude_rad)), NIELL_LAT, row) for row in NIELL_WET]
    sine = math.sin(elevation_rad)
    return float((1 + a / (1 + b / (1 + c))) / (sine + a / (sine + b / (sine + c))))


def wet_covariance(times_s, az_el_deg, *, cn_m_minus_one_third: float, height_m: float,
                   wind_enu_m_s, quadrature_order=16):
    """Covariance эквивалентных ZWD increments относительно начального zenith.

Для field variogram D(x,y)=Cn²|x−y|^(2/3):
Cov(n(x)−n(x0), n(y)−n(y0)) = (D(x,y0)+D(x0,y)−D(x,y)−D(x0,y0))/2.
Интегрируем обе высоты квадратурой Гаусса. У всех лучей одинаковые веса
вертикального интеграла, что сохраняет положительную полуопределённость.
"""
    if cn_m_minus_one_third < 0 or height_m <= 0 or quadrature_order < 4:
        raise PlannerError("ATMOSPHERE_PARAMETERS_INVALID", "Некорректные параметры turbulence")
    times = np.asarray(times_s, dtype=float)
    wind = np.asarray(wind_enu_m_s, dtype=float)
    if wind.shape != (3,) or not np.isfinite(wind).all():
        raise PlannerError("ATMOSPHERE_PARAMETERS_INVALID", "Нужен ветер ENU, m/s")
    nodes, weights = leggauss(quadrature_order)
    heights, weights = (nodes + 1) * height_m / 2, weights * height_m / 2
    reference = np.column_stack([np.zeros_like(heights), np.zeros_like(heights), heights])
    paths = []
    for t, (az, el) in zip(times, az_el_deg):
        az, el = math.radians(az), math.radians(el)
        if el <= 0:
            raise PlannerError("ELEVATION_LIMIT", "Turbulence ray ниже горизонта")
        ray = np.array([math.sin(az) / math.tan(el), math.cos(az) / math.tan(el), 1.])
        paths.append(heights[:, None] * ray[None, :] + t * wind)

    def integrated_distance(left, right):
        """Двойной интеграл вариограммы на конечном вертикальном слое."""
        return float(weights @ cdist(left, right)**(2 / 3) @ weights)

    reference_norm = integrated_distance(reference, reference)
    crossed = [integrated_distance(path, reference) for path in paths]
    covariance = np.zeros((len(paths), len(paths)))
    for i, left in enumerate(paths):
        for j in range(i + 1):
            covariance[i, j] = covariance[j, i] = .5 * cn_m_minus_one_third**2 * (
                crossed[i] + crossed[j] - integrated_distance(left, paths[j]) - reference_norm)
    return covariance_matrix(covariance)


def clock_covariance(times_s, random_walk_s2_per_s: float, integrated_walk_s2_per_s3: float):
    """Сумма RW и integrated RW; аналитическое интегрирование Wiener covariance."""
    if random_walk_s2_per_s < 0 or integrated_walk_s2_per_s3 < 0:
        raise PlannerError("CLOCK_PARAMETERS_INVALID", "Интенсивности clock noise неотрицательны")
    values = np.asarray(times_s, dtype=float)
    lower = np.minimum(values[:, None], values[None, :])
    upper = np.maximum(values[:, None], values[None, :])
    return random_walk_s2_per_s * lower + integrated_walk_s2_per_s3 * lower**2 * (3 * upper - lower) / 6
