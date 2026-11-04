"""Exposure averages of an explicit signal and white-noise uncertainty.

Intervals are sorted and disjoint, in seconds. Missing signal coverage is
unknown. This scalar model does not supply a source or detector calibration.
"""

import math

from mission_planner.errors import PlannerError


def _finite(value):
    try:
        valid = type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        valid = False
    if not valid:
        raise PlannerError('TEMPORAL_MEASUREMENT_INVALID', 'Нужно конечное числовое значение')
    return float(value)


def _ordered(rows, *, signal=False, control_check=None):
    previous = None
    for row in rows:
        if control_check is not None:
            control_check()
        if len(row) != (3 if signal else 2):
            raise PlannerError('TEMPORAL_MEASUREMENT_INVALID', 'Неверный формат временного участка')
        start, end = _finite(row[0]), _finite(row[1])
        if end <= start or not math.isfinite(end - start) or previous is not None and start < previous:
            raise PlannerError('TEMPORAL_MEASUREMENT_INVALID', 'Интервалы положительны, упорядочены и не пересекаются')
        if signal and row[2] is not None:
            _finite(row[2])
        previous = end


def piecewise_exposure_mean(intervals, signal_segments, *, control_check=None):
    """Return the exact time average, or None for gaps/unknown signal values.

Both inputs are reusable sequences of (start, end[, value]). The merge takes
linear time and constant extra storage; a gap between exposures is not sampled.
Overlapping exposures must be unioned by the caller, not counted twice.
"""
    _ordered(intervals, control_check=control_check)
    _ordered(signal_segments, signal=True, control_check=control_check)
    try:
        seconds = math.fsum(end - start for start, end in intervals)
    except OverflowError as error:
        raise PlannerError('TEMPORAL_MEASUREMENT_RANGE', 'Экспозиция вне конечного диапазона') from error
    if not seconds:
        return None
    missing = False

    def contributions():
        nonlocal missing
        index = 0
        for start, end in intervals:
            current = start
            while index < len(signal_segments) and signal_segments[index][1] <= start:
                index += 1
            while index < len(signal_segments) and signal_segments[index][0] < end:
                if control_check is not None:
                    control_check()
                left, right, value = signal_segments[index]
                begin, finish = max(left, start), min(right, end)
                if begin > current or value is None:
                    missing = True
                if value is not None:
                    yield ((finish - begin) / seconds) * value
                current = finish
                if right >= end:
                    break
                index += 1
            if current < end:
                missing = True

    try:
        average = math.fsum(contributions())
    except OverflowError as error:
        raise PlannerError('TEMPORAL_MEASUREMENT_RANGE', 'Средний сигнал вне конечного диапазона') from error
    if missing:
        return None
    if not math.isfinite(average):
        raise PlannerError('TEMPORAL_MEASUREMENT_RANGE', 'Средний сигнал вне конечного диапазона')
    return average


def white_noise_mean_sigma(sigma_reference, reference_exposure_s, exposure_s):
    """Known independent white noise: sigma(T) = sigma_ref sqrt(T_ref/T).

An explicitly zero sigma is a noiseless model control. Unknown noise is not
represented by zero. Correlated noise, drift and read noise need another model.
"""
    sigma, reference, seconds = map(_finite, (sigma_reference, reference_exposure_s, exposure_s))
    if sigma < 0 or reference <= 0 or seconds <= 0:
        raise PlannerError('TEMPORAL_MEASUREMENT_INVALID', 'Sigma неотрицательна, экспозиции положительны')
    if sigma == 0:
        return 0.
    value = sigma * (math.sqrt(reference) / math.sqrt(seconds))
    if not math.isfinite(value) or value <= 0:
        raise PlannerError('TEMPORAL_MEASUREMENT_RANGE', 'Шум вне положительного конечного диапазона')
    return value
