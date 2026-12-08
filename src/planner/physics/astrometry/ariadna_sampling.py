"""Orbit samples required by the native ARIADNA delay-polynomial interpolator."""
import math

from planner.errors import PlannerError


def orbit_sampling_offsets(duration_s, block_s, sample_s):
    """Return the first and last required sample times relative to the scan start."""
    if any(type(x) not in (int, float) or not math.isfinite(x) or x <= 0 for x in (sample_s, block_s)):
        raise PlannerError('DELAY_MODEL_CONFIG_INVALID', 'Задайте положительные шаг и длину блока ARIADNA')
    padding = max(math.ceil(block_s / sample_s - 1e-9), 10) * sample_s
    return -padding, math.ceil(duration_s / sample_s - 1e-9) * sample_s + padding
