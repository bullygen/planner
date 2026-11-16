"""Explicit reserved intervals for a single spacecraft's calendar."""
import math
from mission_planner.errors import PlannerError


def validate_reserved_windows(configuration, *, horizon_s=None):
    """Validate user-declared reservations; no experiment type, cadence or mission year."""
    windows = configuration.get('reserved_windows', [])
    if not isinstance(windows, list):
        raise PlannerError('RESERVED_WINDOW_INVALID', 'Задайте список reserved_windows')
    identifiers, intervals = set(), []
    for window in windows:
        if (not isinstance(window, dict) or not isinstance(window.get('window_id'), str)
                or not window['window_id'].strip() or window['window_id'] in identifiers
                or any(type(window.get(key)) not in (int, float) or not math.isfinite(window[key])
                       for key in ('start_s', 'end_s'))
                or not 0 <= window['start_s'] < window['end_s']
                or horizon_s is not None and window['end_s'] > horizon_s):
            raise PlannerError('RESERVED_WINDOW_INVALID', 'Нужны разные window_id и конечные интервалы внутри горизонта')
        identifiers.add(window['window_id'])
        intervals.append((window['start_s'], window['end_s']))
    ordered = sorted(intervals)
    if any(left[1] > right[0] for left, right in zip(ordered, ordered[1:])):
        raise PlannerError('RESERVED_WINDOW_INVALID', 'Зарезервированные интервалы не должны перекрываться')
    return {'reserved_windows': len(windows)}
