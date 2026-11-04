"""Age of information from delivered timestamps, without a time raster.

Delta(t)=t-max(generation timestamps received by t). Integrate the affine
segments exactly; an unknown initial version leaves the preceding interval
undefined. Model/receipt completeness is the caller's responsibility.
Reference: Yates et al., https://arxiv.org/abs/2007.08564, section II.
"""

import math

from mission_planner.errors import PlannerError


def finite_number(value, field):
    try:
        valid = type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        valid = False
    if not valid:
        raise PlannerError('FRESHNESS_INPUT_INVALID', 'Нужно конечное числовое значение', field=field)
    return float(value)


def age_of_information(updates, *, start_s, end_s, initial_generated_at_s=None,
                       segment_sink=None, control_check=None):
    """Consume ordered (generated_at_s, received_at_s) pairs in O(1) extra RAM.

    Receipts must be nondecreasing in arrival time and not precede start_s.
    Arrivals at start update the initial state; an arrival at end affects final
    age but not the preceding integral. maximum_age_s is the supremum, including
    the left limit before a delivery. Older/out-of-order versions never age a
    receiver backwards to stale information. Duplicate timestamps do not reset it.
    An unknown initial version has the causal upper bound start_s. Older
    packets alone cannot resolve it; a version generated at/after start_s can.
    """
    start, end = finite_number(start_s, 'start_s'), finite_number(end_s, 'end_s')
    if end <= start or not math.isfinite(end - start):
        raise PlannerError('FRESHNESS_INPUT_INVALID', 'Нужен конечный интервал положительной длины')
    latest = None if initial_generated_at_s is None else finite_number(initial_generated_at_s, 'initial_generated_at_s')
    if latest is not None and latest > start:
        raise PlannerError('FRESHNESS_INPUT_INVALID', 'Начальная версия не может быть из будущего')
    current, previous_arrival = start, start
    known_duration = unknown_duration = area = compensation = 0.
    maximum = None
    lower_bound = latest
    applied = ignored = unresolved = 0

    def advance(until):
        nonlocal current, known_duration, unknown_duration, area, compensation, maximum
        if control_check is not None:
            control_check()
        duration = until - current
        if not duration:
            return
        row = {'start_s': current, 'end_s': until, 'generation_time_s': latest,
               'age_start_s': None, 'age_end_s': None, 'area_s2': None}
        if latest is None:
            unknown_duration += duration
        else:
            age_start, age_end = current - latest, until - latest
            increment = duration * (age_start + .5 * duration)
            if not all(math.isfinite(value) for value in (age_start, age_end, increment)):
                raise PlannerError('FRESHNESS_NUMERIC_RANGE', 'Возраст/интеграл вне конечного диапазона')
            term = increment - compensation
            total = area + term
            compensation = (total - area) - term
            area = total
            known_duration += duration
            maximum = age_end if maximum is None else max(maximum, age_end)
            row.update(age_start_s=age_start, age_end_s=age_end, area_s2=increment)
        if segment_sink is not None:
            segment_sink(row)
        current = until

    for generated, received in updates:
        generated = finite_number(generated, 'generated_at_s')
        received = finite_number(received, 'received_at_s')
        if received < previous_arrival or generated > received:
            raise PlannerError('FRESHNESS_INPUT_INVALID', 'Нужны упорядоченные поступления без генерации из будущего')
        previous_arrival = received
        if received > end:
            break
        advance(received)
        if latest is None and generated < start:
            # Unknown u(start) can be newer than this old packet. A receipt
            # generated at/after start dominates that causal upper bound; an
            # older receipt only supplies a lower bound, not an exact clock.
            if lower_bound is None or generated > lower_bound:
                lower_bound = generated
                unresolved += 1
            else:
                ignored += 1
        elif latest is None or generated > latest:
            latest = generated
            lower_bound = generated
            applied += 1
        else:
            ignored += 1
    advance(end)
    final_age = end - latest if latest is not None else None
    if not math.isfinite(area) or final_age is not None and not math.isfinite(final_age):
        raise PlannerError('FRESHNESS_NUMERIC_RANGE', 'Суммарный возраст вне конечного диапазона')
    complete = unknown_duration == 0
    return {'status': 'VALID' if complete else 'UNKNOWN',
        'reason': None if complete else 'initial_information_unavailable',
        'mean_age_s': area / (end - start) if complete else None,
        'maximum_age_s': maximum if complete else None, 'final_age_s': final_age,
        'known_integral_s2': area, 'known_duration_s': known_duration, 'unknown_duration_s': unknown_duration,
        'mean_age_on_known_interval_s': area / known_duration if known_duration else None,
        'updates_applied': applied, 'obsolete_or_duplicate_updates': ignored,
        'unresolved_initial_updates': unresolved,
        'maximum_definition': 'supremum_including_left_limits_before_arrival'}


def regular_sampling_capture_probability(*, event_duration_s, cadence_s):
    """Toy benchmark only: uniform random phase and ideal instantaneous detection."""
    duration = finite_number(event_duration_s, 'event_duration_s')
    cadence = finite_number(cadence_s, 'cadence_s')
    if duration < 0 or cadence <= 0:
        raise PlannerError('EVENT_MODEL_INVALID', 'Нужны L>=0 и cadence>0')
    return min(1., duration / cadence)
