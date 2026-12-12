"""Matplotlib tick locations and display labels for interactive plots of recorded values."""

import math
from decimal import Decimal


def _power(exponent):
    return '10' + str(exponent).translate(str.maketrans('-0123456789', '⁻⁰¹²³⁴⁵⁶⁷⁸⁹'))


def _offset_label(value, spacing=None):
    raw = abs(float(value))
    number = Decimal(repr(raw)).normalize()
    if spacing and math.isfinite(spacing):
        # Remove a binary rounding tail only when even adjacent displayed ticks stay unambiguous.
        shorter = Decimal(format(raw, '.15g')).normalize()
        tolerance = min(Decimal(str(math.ulp(raw))), Decimal(str(spacing)) / 1000)
        if abs(shorter - number) <= tolerance:
            number = shorter
    exponent = number.adjusted()
    if exponent >= 4 or exponent <= -3:
        mantissa = number.scaleb(-exponent).normalize()
        digits = ('' if mantissa == 1 else format(mantissa,'f').replace('.', ',') + '×') + _power(exponent)
    else:
        digits = format(number,'f').replace('.', ',')
    return ('+ ' if value > 0 else '− ') + digits


def axis_ticks(low, high, *, pad=False, count=5, locations=None):
    """Preserve physical coordinates; only the printed labels use offset and scale."""
    from matplotlib.ticker import MaxNLocator, ScalarFormatter

    if low is None or high is None or not math.isfinite(low) or not math.isfinite(high):
        return None
    if low == high:
        half = abs(low) * 1e-6 if low else 0.5
        low, high = low - half, high + half
    elif pad:
        margin = (high - low) * 0.07
        low -= margin
        high += margin
    if not math.isfinite(low) or not math.isfinite(high) or not math.isfinite(high-low) or low==high:
        return None
    locator = MaxNLocator(nbins=count, steps=[1, 2, 2.5, 5, 10], min_n_ticks=2)
    ticks = [float(t) for t in (locations if locations is not None else locator.tick_values(low, high)) if low <= t <= high]
    formatter = ScalarFormatter(useOffset=True, useMathText=False)
    formatter.create_dummy_axis()
    formatter.axis.set_view_interval(low, high)
    formatter.set_powerlimits((-3, 4))
    formatter.set_locs(ticks)
    note = []
    if formatter.orderOfMagnitude:
        note.append('×' + _power(formatter.orderOfMagnitude))
    if formatter.offset:
        ordered = sorted(set(ticks))
        spacing = min((b - a for a, b in zip(ordered, ordered[1:])), default=None)
        note.append(_offset_label(formatter.offset, spacing))
    return {'range': [low, high], 'values': ticks, 'labels': [formatter(t).replace('.', ',') for t in ticks],
            'note': ' '.join(note), 'offset': float(formatter.offset), 'power': int(formatter.orderOfMagnitude)}


def clock_ticks(epoch, low, high):
    """Use natural second/minute/hour/day boundaries for the calendar's clock axis."""
    from datetime import timezone
    from astropy.time import Time, TimeDelta
    from matplotlib.dates import AutoDateLocator, MINUTELY, SECONDLY, num2date
    from matplotlib.ticker import MaxNLocator
    from planner.physics.astrometry.time import utc_time

    if high-low < 0.01 or max(abs(low), abs(high)) > 366 * 10000 * 86400:
        return []
    origin = utc_time(epoch)
    bounds = origin + TimeDelta([low, high], format='sec')
    if high-low < 180:
        # An offset axis stays uniform through 23:59:60, including windows
        # that begin inside that second. Align to the first visible UTC minute.
        second = float(bounds[0].utc.ymdhms.second)
        values = MaxNLocator(nbins=6, steps=[1, 2, 2.5, 5, 10]).tick_values(second, second + (high-low))
        offsets = [round(low + (float(value)-second), 9) for value in values]
    else:
        try:
            start, end = bounds.utc.to_datetime(timezone=timezone.utc, leap_second_strict='silent')
            locator = AutoDateLocator(tz=timezone.utc, minticks=3, maxticks=7)
            locator.intervald[SECONDLY] = locator.intervald[MINUTELY] = [1, 2, 5, 10, 15, 30]
            dates = num2date(locator.tick_values(start, end), tz=timezone.utc)
            offsets = [round(float(t), 9) for t in (Time(dates, scale='utc') - origin).sec] if dates else []
        except (ValueError, OverflowError):
            return []
    return [t for t in offsets if low <= t <= high]


def utc_labels(epoch, offsets):
    """UTC instants for just the visible ticks and action starts, from planner's epoch."""
    from astropy.time import TimeDelta
    from planner.physics.astrometry.time import utc_time

    if not offsets:
        return []
    times = utc_time(epoch) + TimeDelta(offsets, format='sec')
    return [instant + 'Z' for instant in times.utc.isot]
