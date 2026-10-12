"""Астрометрия IAU 2006/2000A через ERFA/Astropy; сеть в runtime не нужна.

ITRS↔GCRS: IERS Conventions 2010, глава 5, формула 5.1; реализация ERFA c2t06a.
UTC→TT/UT1 использует явно переданный UT1-UTC. Направление ICRS преобразуется
в GCRS с аберрацией через Astropy. Геометрическая задержка — плоская волна;
полная релятивистская VLBI-модель не подменяется этим приближением.
"""

import math
from functools import lru_cache
from collections.abc import Mapping
from numbers import Real

import astropy.units as u
import erfa
import numpy as np
from astropy.coordinates import GCRS, SkyCoord
from astropy.time import Time, TimeDelta
from astropy.utils import iers

from mission_planner.errors import PlannerError

iers.conf.auto_download = False
C_M_S = 299792458.0


@lru_cache(maxsize=8192)
def times(epoch_utc: str, offset_s: float, dut1_s: float) -> Time:
    """Шкалы времени без неявной сетевой подгрузки EOP; offset — SI-секунды."""
    from mission_planner.physics.time import utc_time
    if not math.isfinite(offset_s) or not math.isfinite(dut1_s):
        raise PlannerError("TIME_INVALID", "Offset и UT1−UTC должны быть конечными")
    value = utc_time(epoch_utc) + TimeDelta(offset_s, format="sec")
    value.delta_ut1_utc = dut1_s
    return value


def times_array(epoch_utc: str, offsets_s, dut1_s: float) -> Time:
    """Те же SI offsets и шкалы UTC/TT/UT1 для пакета, без округления отсчётов."""
    offsets = np.asarray(offsets_s, dtype=float)
    if offsets.ndim != 1 or not np.isfinite(offsets).all() or not math.isfinite(dut1_s):
        raise PlannerError("TIME_INVALID", "Нужен конечный одномерный массив SI-секунд и DUT1")
    from mission_planner.physics.time import utc_time
    value = utc_time(epoch_utc) + TimeDelta(offsets, format="sec")
    value.delta_ut1_utc = dut1_s
    return value


def earth_matrices(epoch_utc: str, offsets_s, xp_rad: float, yp_rad: float, dut1_s: float):
    """Пакет IAU 2006/2000A GCRS→ITRS; каждый отсчёт вычисляется ERFA c2t06a."""
    if not all(math.isfinite(v) for v in (xp_rad, yp_rad, dut1_s)):
        raise PlannerError("PHYSICAL_INPUT_INVALID", "EOP должны быть конечными")
    value = times_array(epoch_utc, offsets_s, dut1_s)
    return erfa.c2t06a(value.tt.jd1, value.tt.jd2, value.ut1.jd1, value.ut1.jd2, xp_rad, yp_rad)


@lru_cache(maxsize=8192)
def earth_matrix(epoch_utc: str, offset_s: float, xp_rad: float, yp_rad: float, dut1_s: float):
    """Матрица GCRS → ITRS; xp/yp в радианах, DUT1 в секундах."""
    value = times(epoch_utc, offset_s, dut1_s)
    matrix = erfa.c2t06a(value.tt.jd1, value.tt.jd2, value.ut1.jd1, value.ut1.jd2, xp_rad, yp_rad)
    matrix.setflags(write=False)
    return matrix


def eop_values(config: dict) -> tuple[float, float, float]:
    """Не угадывать недостающие EOP: даже нулевой sandbox prior задаётся явно."""
    try:
        eop = config["eop"]
        values = tuple(float(eop[k]) for k in ("xp_rad", "yp_rad", "dut1_s"))
    except (KeyError, TypeError) as error:
        raise PlannerError("PHYSICAL_INPUT_MISSING", "Нужны xp_rad, yp_rad и dut1_s") from error
    if not all(math.isfinite(v) for v in values):
        raise PlannerError("PHYSICAL_INPUT_INVALID", "EOP должны быть конечными")
    return values


def unit_direction(ra_rad: float, dec_rad: float) -> np.ndarray:
    """ICRS единичный вектор из RA/Dec, заданных в радианах."""
    if not math.isfinite(ra_rad) or not -math.pi / 2 <= dec_rad <= math.pi / 2:
        raise PlannerError("COORDINATES_INVALID", "Некорректные координаты источника")
    return np.array([math.cos(dec_rad) * math.cos(ra_rad), math.cos(dec_rad) * math.sin(ra_rad), math.sin(dec_rad)])


def source_coordinates(source):
    """Каталожный контракт ICRF: конечные RA/Dec в rad, без догадки о frame.

Буквенная метка ICRF в APS обозначает каталожные ICRS направления. Apparent
GCRS получается отдельно через Astropy, а не переименованием этих координат.
"""
    if not isinstance(source, Mapping) or source.get("frame") != "ICRF":
        raise PlannerError("SOURCE_FRAME_UNSUPPORTED", "Нужен явно заданный frame=ICRF для каталожного источника")
    coordinates = source.get("ra_rad"), source.get("dec_rad")
    if (any(isinstance(value, bool) or not isinstance(value, Real) or not math.isfinite(value) for value in coordinates)
            or not 0 <= coordinates[0] < 2 * math.pi or not -math.pi / 2 <= coordinates[1] <= math.pi / 2):
        raise PlannerError("COORDINATES_INVALID", "Нужны RA в [0,2π) и Dec в [−π/2,π/2], в радианах")
    return coordinates


@lru_cache(maxsize=32768)
def apparent_direction(ra_rad: float, dec_rad: float, epoch_utc: str, offset_s: float, dut1_s: float):
    """Вектор луча в GCRS; стандартная геоцентрическая аберрация Astropy."""
    unit_direction(ra_rad, dec_rad)
    target = SkyCoord(ra=ra_rad * u.rad, dec=dec_rad * u.rad, frame="icrs")
    vector = target.transform_to(GCRS(obstime=times(epoch_utc, offset_s, dut1_s))).cartesian.xyz.value
    vector.setflags(write=False)
    return vector


def az_el(source: dict, station: dict, epoch_utc: str, offset_s: float, eop: tuple) -> tuple[float, float]:
    """Геометрические az/el (градусы) относительно эллипсоида WGS84, без рефракции."""
    ra, dec = source_coordinates(source)
    xyz = np.asarray(station["ecef_m"], dtype=float)
    if xyz.shape != (3,) or not np.isfinite(xyz).all() or np.linalg.norm(xyz) < 1:
        raise PlannerError("STATION_COORDINATES_INVALID", "Нужны ненулевые ECEF координаты станции")
    lon, lat, _ = erfa.gc2gd(1, xyz)
    terrestrial = earth_matrix(epoch_utc, offset_s, *eop) @ apparent_direction(
        ra, dec, epoch_utc, offset_s, eop[2])
    east = np.array([-math.sin(lon), math.cos(lon), 0.])
    north = np.array([-math.sin(lat) * math.cos(lon), -math.sin(lat) * math.sin(lon), math.cos(lat)])
    up = np.array([math.cos(lat) * math.cos(lon), math.cos(lat) * math.sin(lon), math.sin(lat)])
    return math.degrees(math.atan2(terrestrial @ east, terrestrial @ north)) % 360, math.degrees(math.asin(np.clip(terrestrial @ up, -1, 1)))


def geometric_delay(source: dict, station_a: dict, station_b: dict, epoch_utc: str, offset_s: float, eop: tuple) -> float:
    """τ_b−τ_a=−b·s/c для плоской волны; знак согласован с nuisance b−a."""
    ra, dec = source_coordinates(source)
    baseline = np.asarray(station_b["ecef_m"]) - np.asarray(station_a["ecef_m"])
    direction = apparent_direction(ra, dec, epoch_utc, offset_s, eop[2])
    return float(-baseline @ earth_matrix(epoch_utc, offset_s, *eop) @ direction / C_M_S)


def eop_partials(source: dict, a: dict, b: dict, epoch: str, offset: float, eop: tuple) -> np.ndarray:
    """Центральные производные задержки по xp [rad], yp [rad], UT1 [s]."""
    result = []
    for index, epsilon in enumerate((1e-7, 1e-7, 0.1)):
        left, right = list(eop), list(eop)
        left[index] -= epsilon
        right[index] += epsilon
        result.append((geometric_delay(source, a, b, epoch, offset, tuple(right)) -
                       geometric_delay(source, a, b, epoch, offset, tuple(left))) / (2 * epsilon))
    return np.asarray(result)


def uvw(baseline_m, ra_rad: float, dec_rad: float, wavelength_m: float):
    """Проекция базы в касательную плоскость (u восток, v север), в λ."""
    if wavelength_m <= 0:
        raise PlannerError("UNITS_MISMATCH", "Длина волны должна быть положительной")
    east = np.array([-math.sin(ra_rad), math.cos(ra_rad), 0.])
    north = np.array([-math.sin(dec_rad) * math.cos(ra_rad), -math.sin(dec_rad) * math.sin(ra_rad), math.cos(dec_rad)])
    return np.array([east, north, unit_direction(ra_rad, dec_rad)]) @ np.asarray(baseline_m) / wavelength_m
