"""CCSDS OEM: явные frame/time/units, Hermite interpolation и диагностика ошибок."""

import hashlib
import warnings
from pathlib import Path

import erfa
import numpy as np
from astropy.time import Time
from scipy.interpolate import CubicHermiteSpline, PPoly

from mission_planner.errors import PlannerError
from mission_planner.physics.astrometry.geometry import source_coordinates
from mission_planner.physics.astrometry.geometry import unit_direction
from mission_planner.physics.astrometry.time import utc_time


class OrbitTable:
    """OEM Earth/EME2000 km, km/s преобразуется в GCRS m, m/s без extrapolation."""

    def __init__(self, path, *, max_gap_s):
        if isinstance(max_gap_s, bool) or not np.isfinite(max_gap_s) or max_gap_s <= 0:
            raise PlannerError("ORBIT_CADENCE_INVALID", "max_gap_s должен быть конечным положительным числом")
        source = Path(path)
        header, dates, states = {}, [], []
        segments = 0
        source_hash = hashlib.sha256()
        # Не держать одновременно исходный текст, splitlines и разобранные узлы.
        # Hash относится к тем же байтам, из которых построен интерполятор.
        with source.open('rb') as stream:
            for raw in stream:
                source_hash.update(raw)
                line = raw.decode('utf-8').strip()
                if line == "META_START":
                    segments += 1
                    if segments > 1:
                        raise PlannerError("ORBIT_SEGMENT_UNSUPPORTED", "Разделите OEM на отдельные segments с однозначными frame/time")
                if "=" in line:
                    key, value = line.split("=", 1)
                    header[key.strip()] = value.strip()
                elif line and line[0].isdigit() and "T" in line:
                    columns = line.split()
                    if len(columns) != 7:
                        raise PlannerError("ORBIT_FORMAT_INVALID", "OEM строка должна иметь time и 6 компонентов")
                    dates.append(columns[0])
                    states.append([float(value) for value in columns[1:]])
        if header.get("CENTER_NAME") != "EARTH" or header.get("REF_FRAME") != "EME2000" or header.get("TIME_SYSTEM") != "UTC":
            raise PlannerError("ORBIT_FRAME_UNSUPPORTED", "Нужен явно Earth/EME2000/UTC OEM")
        if len(dates) < 3:
            raise PlannerError("ORBIT_FORMAT_INVALID", "Недостаточно строк орбиты")
        with warnings.catch_warnings(record=True) as time_warnings:
            warnings.simplefilter("always", erfa.ErfaWarning)
            raw_times = Time(dates, format="isot", scale="utc")
            self.epoch = raw_times[0]
            raw_seconds = np.asarray((raw_times.tai - self.epoch.tai).to_value("sec"))
        raw_intervals = np.diff(raw_seconds)
        if np.any(raw_intervals < 0):
            raise PlannerError("ORBIT_CADENCE_INVALID", "OEM timestamps не упорядочены")
        # Повторное время может обозначать импульс Δv. Сохраняем обе скорости;
        # polynomial слева заканчивается pre-burn, справа начинается post-burn.
        self.seconds, first, counts = np.unique(raw_seconds, return_index=True, return_counts=True)
        self.times = raw_times[first]
        intervals = np.diff(self.seconds)
        if len(intervals) < 1 or max_gap_s <= 0 or np.max(intervals) > max_gap_s:
            raise PlannerError("ORBIT_CADENCE_INVALID", "Неупорядоченные даты или непокрытый разрыв OEM",
                               max_gap_s=float(np.max(intervals)))
        states = np.asarray(states)
        if not np.isfinite(states).all():
            raise PlannerError("ORBIT_FORMAT_INVALID", "Неконечные координаты/скорости")
        # SOFA/ERFA bp00: rb преобразует GCRS в mean J2000.0; для OEM нужна обратная.
        bias, _, _ = erfa.bp00(2451545., 0.)
        all_position = states[:, :3] @ bias * 1000
        all_velocity = states[:, 3:] @ bias * 1000
        last = first + counts - 1
        if any(not np.array_equal(all_position[left], all_position[right]) for left, right in zip(first, last)):
            raise PlannerError("ORBIT_DISCONTINUOUS_POSITION", "Различные положения при одном OEM timestamp")
        self.position_m = all_position[first]
        self.velocity_before_m_s, self.velocity_m_s = all_velocity[first], all_velocity[last]
        self.maneuvers = [{"offset_s": float(self.seconds[k]), "delta_v_m_s": (all_velocity[right] - all_velocity[left]).tolist()}
                          for k, (left, right) in enumerate(zip(first, last))
                          if not np.array_equal(all_velocity[left], all_velocity[right])]
        h = intervals[:, None]
        slope = np.diff(self.position_m, axis=0) / h
        v0, v1 = self.velocity_m_s[:-1], self.velocity_before_m_s[1:]
        coefficients = np.array([(v0 + v1 - 2 * slope) / h**2, (3 * slope - 2 * v0 - v1) / h,
                                 v0, self.position_m[:-1]])
        self.interpolator = PPoly(coefficients, self.seconds, extrapolate=False)
        self.provenance = {"sha256": source_hash.hexdigest(), "rows": len(dates), "original_frame": "EME2000",
                           "output_frame": "GCRS", "time_scale": "UTC→TAI SI offsets", "position_unit": "m",
                           "median_cadence_s": float(np.median(intervals)), "min_cadence_s": float(np.min(intervals)),
                           "max_cadence_s": float(np.max(intervals)), "interpolation": "cubic_Hermite_position_velocity",
                           "first_utc": dates[0], "last_utc": dates[-1], "duplicate_timestamps": int(np.sum(counts - 1)),
                           "maneuvers": self.maneuvers, "time_warnings": sorted({str(w.message) for w in time_warnings}),
                           "leap_seconds_policy": "Таблица ERFA на дату установки; будущие leap seconds неизвестны"}

    def sample(self, offset_s):
        """Получить состояние; запрещены экстраполяция и подмена орбиты двухтельным приближением."""
        values = np.asarray(offset_s, dtype=float)
        # Вычитание двухчастных JD может дать несколько picoseconds у точной
        # границы. Разрешена только эта численная погрешность, не extrapolation.
        if not np.isfinite(values).all() or np.any(values < -1e-8) or np.any(values > self.seconds[-1] + 1e-8):
            raise PlannerError("ORBIT_TIME_OUTSIDE", "Время вне таблицы орбиты")
        values = np.clip(values, 0., self.seconds[-1])
        return self.interpolator(values), self.interpolator(values, 1)

    def offsets(self, epoch_utc, offsets_s):
        """Перевести seconds от snapshot epoch в seconds от первого OEM отсчёта."""
        epoch = utc_time(epoch_utc)
        return float((epoch.tai - self.epoch.tai).to_value("sec")) + np.asarray(offsets_s)

    def interpolation_diagnostics(self, stride=10):
        """Leave-one-out: интерполировать пропущенный настоящий узел по двум соседям."""
        if type(stride) is not int or stride < 1:
            raise PlannerError("ORBIT_DIAGNOSTICS_INVALID", "stride должен быть положительным целым")
        indices = np.arange(1, len(self.seconds) - 1, stride)
        errors = []
        for index in indices:
            if not np.array_equal(self.velocity_m_s[index], self.velocity_before_m_s[index]):
                continue
            pair = [index - 1, index + 1]
            velocities = [self.velocity_m_s[index - 1], self.velocity_before_m_s[index + 1]]
            interpolator = CubicHermiteSpline(self.seconds[pair], self.position_m[pair], velocities)
            errors.append(float(np.linalg.norm(interpolator(self.seconds[index]) - self.position_m[index])))
        return {"samples": len(errors), "rms_position_m": float(np.sqrt(np.mean(np.square(errors)))) if errors else None,
                "max_position_m": max(errors) if errors else None, "interpretation": "Оценка на удвоенном шаге; не строгая граница ошибки между узлами"}

    def projected_windows(self, source, *, window_s=259200., max_mean_projected_baseline_m, step_s=3600.,
                          start_offset_s=0., end_offset_s=None):
        """Геометрический prefilter D=|r×s|; порог и интервал поиска задаются явно.

Среднее интегрируется методом трапеций только внутри фактического окна, включая
неполный последний шаг. Это не качество изображения и не visibility наземной
сети; окончательные baselines и science рассчитывает L4 для исполненных scans.
"""
        direction = unit_direction(*source_coordinates(source))
        end = self.seconds[-1] if end_offset_s is None else end_offset_s
        if (not np.isfinite([window_s, step_s, max_mean_projected_baseline_m, start_offset_s, end]).all()
                or window_s <= 0 or step_s <= 0 or max_mean_projected_baseline_m <= 0
                or not 0 <= start_offset_s < end <= self.seconds[-1]):
            raise PlannerError("WINDOW_INVALID", "Нужны положительные window/step/предел базы")
        if window_s > end - start_offset_s:
            return []
        samples = np.r_[np.arange(start_offset_s, end, step_s), end]

        def projected_at(times):
            """Норма геоцентрической проекции в касательную плоскость, метры."""
            position, _ = self.sample(times)
            return np.linalg.norm(position - np.outer(position @ direction, direction), axis=1)

        projected = projected_at(samples)
        cumulative = np.r_[0., np.cumsum((projected[:-1] + projected[1:]) * np.diff(samples) / 2)]
        starts = samples[samples + window_s <= end + 1e-8]
        ends = np.minimum(starts + window_s, end)
        endpoints = projected_at(ends)
        candidates = []
        for left, (begin, stop, endpoint) in enumerate(zip(starts, ends, endpoints)):
            right = int(np.searchsorted(samples, stop, side='right')) - 1
            partial = (stop - samples[right]) * (projected[right] + endpoint) / 2
            mean = (cumulative[right] - cumulative[left] + partial) / window_s
            if mean <= max_mean_projected_baseline_m:
                candidates.append({"start_offset_s": float(begin), "end_offset_s": float(stop),
                                   "mean_projected_baseline_m": float(mean), "criterion": "geocentric_window_proxy",
                                   "quadrature": "trapezoid_with_exact_endpoint", "quadrature_step_s": step_s})
        return sorted(candidates, key=lambda row: row["mean_projected_baseline_m"])
