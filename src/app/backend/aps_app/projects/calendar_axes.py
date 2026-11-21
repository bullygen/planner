"""Matplotlib tick locations and display labels for interactive plots of recorded values."""

import math
from decimal import Decimal


def _power(exponent):
    return '10' + str(exponent).translate(str.maketrans('-0123456789', '⁻⁰¹²³⁴⁵⁶⁷⁸⁹'))


def _offset_label(value):
    number = Decimal(repr(abs(float(value)))).normalize()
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
        note.append(_offset_label(formatter.offset))
    return {'range': [low, high], 'values': ticks, 'labels': [formatter(t).replace('.', ',') for t in ticks],
            'note': ' '.join(note), 'offset': float(formatter.offset), 'power': int(formatter.orderOfMagnitude)}


def clock_ticks(epoch, low, high):
    """Use natural second/minute/hour/day boundaries for the calendar's clock axis."""
    from datetime import datetime, timedelta, timezone
    from matplotlib.dates import AutoDateLocator, MINUTELY, SECONDLY, num2date

    if high-low < 0.01:
        return []
    try:
        base = datetime.fromisoformat(epoch.replace('Z', '+00:00'))
        if base.tzinfo is None:
            base = base.replace(tzinfo=timezone.utc)
        start, end = base+timedelta(seconds=low), base+timedelta(seconds=high)
        locator = AutoDateLocator(tz=timezone.utc, minticks=3, maxticks=7)
        locator.intervald[SECONDLY] = locator.intervald[MINUTELY] = [1,2,5,10,15,30]
        ticks = locator.tick_values(start,end)
        seconds = [(num2date(value,tz=timezone.utc)-base).total_seconds() for value in ticks]
        return [t for t in seconds if low <= t <= high]
    except (OverflowError, ValueError):
        return []
