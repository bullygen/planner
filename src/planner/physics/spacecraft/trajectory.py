"""Интерполяция переданной траектории без замены её уравнениями движения.

Положения и скорости задаются в геоцентрической геометрической системе,
согласованной с контрактом SOAP geometric_ICRF. Это не модель задержек,
не поправка за световое время и не оценка точности исходной эфемериды.
"""

import json
from copy import deepcopy
from hashlib import sha256

import numpy as np
from scipy.interpolate import CubicHermiteSpline

from planner.errors import PlannerError
from planner.physics.astrometry.time import utc_time


def _numbers(value):
    raw = np.asarray(value)
    if raw.dtype.kind not in "iuf":
        raise PlannerError("TRAJECTORY_INVALID", "Нужен массив чисел")
    values = np.array(raw, dtype=float, order="C", copy=True)
    if not np.isfinite(values).all():
        raise PlannerError("TRAJECTORY_INVALID", "Нужны конечные значения")
    return values


class SampledTrajectory:
    """Положение/скорость в m и m/s по SI-секундам от явной UTC-эпохи.

    Кубический Hermite использует обе граничные скорости. Между узлами
    предполагается гладкое движение; скачки скорости требуют раздельных
    участков, а не сглаживания импульса этим объектом.
    """

    def __init__(
        self, *, epoch_utc, offsets_s, positions_m, velocities_m_s, frame, max_gap_s, provenance=None
    ):
        if frame != "geometric_ICRF":
            raise PlannerError(
                "TRAJECTORY_FRAME_UNSUPPORTED",
                "Нужен явный geometric_ICRF; преобразование другой системы не подразумевается",
            )
        try:
            self.epoch = utc_time(epoch_utc)
            times, positions, velocities = map(_numbers, (offsets_s, positions_m, velocities_m_s))
            if (
                times.ndim != 1
                or len(times) < 2
                or positions.shape != (len(times), 3)
                or velocities.shape != positions.shape
                or np.any(np.diff(times) <= 0)
                or type(max_gap_s) not in (int, float)
                or not np.isfinite(max_gap_s)
                or max_gap_s <= 0
                or np.any(np.diff(times) > max_gap_s)
            ):
                raise ValueError("shape or cadence")
        except (TypeError, ValueError, OverflowError) as error:
            raise PlannerError(
                "TRAJECTORY_INVALID",
                "Нужны конечные согласованные положения/скорости и возрастающие времена без непокрытых разрывов",
            ) from error
        self.epoch_utc, self.frame = epoch_utc, frame
        self.offsets_s, self.positions_m, self.velocities_m_s = times, positions, velocities
        self.max_gap_s, self.provenance = max_gap_s, deepcopy(provenance or {})
        if not isinstance(self.provenance, dict):
            raise PlannerError("TRAJECTORY_INVALID", "Происхождение задаётся словарём JSON")
        try:
            metadata = json.dumps(
                {"epoch": epoch_utc, "frame": frame, "max_gap_s": max_gap_s, "provenance": self.provenance},
                sort_keys=True,
                allow_nan=False,
            ).encode()
        except (TypeError, ValueError) as error:
            raise PlannerError("TRAJECTORY_INVALID", "Нужны конечные JSON-данные происхождения") from error
        hasher = sha256(metadata)
        for values in (times, positions, velocities):
            hasher.update(values.data)
        self.identity = hasher.hexdigest()
        self._interpolator = CubicHermiteSpline(times, positions, velocities, extrapolate=False)
        for values in (times, positions, velocities):
            values.setflags(write=False)

    @property
    def interval_s(self):
        return float(self.offsets_s[0]), float(self.offsets_s[-1])

    def offsets(self, epoch_utc, offsets_s):
        """Перевести SI-секунды другой эпохи, сохраняя шкалу TAI на скачках UTC."""
        try:
            return float((utc_time(epoch_utc).tai - self.epoch.tai).to_value("sec")) + _numbers(offsets_s)
        except (TypeError, ValueError, OverflowError) as error:
            raise PlannerError("TRAJECTORY_TIME_INVALID", "Нужны конечные времена запроса") from error

    def sample(self, offset_s):
        """Вернуть (position_m, velocity_m_s); за пределами покрытия — явный отказ."""
        try:
            values = _numbers(offset_s)
        except (TypeError, ValueError, OverflowError) as error:
            raise PlannerError("TRAJECTORY_TIME_INVALID", "Нужно конечное числовое время") from error
        begin, end = self.interval_s
        if np.any(values < begin - 1e-8) or np.any(values > end + 1e-8):
            raise PlannerError("TRAJECTORY_TIME_OUTSIDE", "Эфемерида не покрывает запрошенное время")
        values = np.clip(values, begin, end)
        return self._interpolator(values), self._interpolator(values, 1)

    def to_dict(self):
        """Независимые числовые данные для сохранения, без Python-кода в проекте."""
        return {
            "epoch_utc": self.epoch_utc,
            "frame": self.frame,
            "offsets_s": self.offsets_s.tolist(),
            "positions_m": self.positions_m.tolist(),
            "velocities_m_s": self.velocities_m_s.tolist(),
            "max_gap_s": self.max_gap_s,
            "provenance": deepcopy(self.provenance),
        }
