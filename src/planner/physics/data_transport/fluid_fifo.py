"""Exact completion-time map for a constant-rate, work-conserving fluid FIFO.

For cumulative service x since step start, departure time is
start + max(x/service_rate, (x-initial_buffer)/production_rate, 0).
The second bound prevents transmitting bytes before they have been produced.
"""

import math

from planner.errors import PlannerError
from planner.physics.data_transport.freshness import finite_number


def fifo_departure_segments(*, generated_start_s, generated_end_s, chunk_rate_bytes_s,
                            consumed_before_bytes, initial_bytes, production_bytes_s,
                            service_bytes_s, start_s, end_s):
    """Map generation time to departure time with at most two affine segments, without allocating a bitstream."""
    values = {key: finite_number(value, key) for key, value in locals().copy().items()}
    g0, g1 = values['generated_start_s'], values['generated_end_s']
    rate, offset = values['chunk_rate_bytes_s'], values['consumed_before_bytes']
    initial, production, service = values['initial_bytes'], values['production_bytes_s'], values['service_bytes_s']
    start, end = values['start_s'], values['end_s']
    span, volume = end - start, (g1 - g0) * rate
    if (g1 <= g0 or rate <= 0 or service <= 0 or span <= 0 or min(offset, initial, production) < 0
            or not math.isfinite(volume) or not math.isfinite(span)):
        raise PlannerError('FIFO_TIMING_INVALID', 'Нужны положительные интервалы/темпы и неотрицательные объёмы')
    def departure(cumulative):
        generation_wait = (cumulative - initial) / production if cumulative > initial and production > 0 else 0.
        if cumulative > initial and production == 0:
            raise PlannerError('FIFO_TIMING_INVALID', 'Переданные данные не были произведены')
        elapsed = max(cumulative / service, generation_wait)
        tolerance = 1e-10 * max(1., span)
        if not math.isfinite(elapsed) or elapsed > span + tolerance:
            raise PlannerError('FIFO_TIMING_INVALID', 'Чтение превышает производство или capacity интервала')
        result = start + min(span, elapsed)
        if not math.isfinite(result):
            raise PlannerError('FIFO_TIMING_RANGE', 'Время выхода вне численного диапазона')
        return result
    points = [0., volume]
    if service > production > 0:
        crossover = initial / (1. - production / service)
        if offset < crossover < offset + volume:
            # Порог в байтах может округлиться к самой границе во времени.
            # Делим только при двух положительных отрезках, без допуска.
            split = crossover - offset
            if g0 < g0 + split / rate < g1:
                points.insert(1, split)
    result = []
    for left, right in zip(points[:-1], points[1:], strict=True):
        generated_start, generated_end = g0 + left / rate, g1 if right == volume else g0 + right / rate
        sent_start, sent_end = departure(offset + left), departure(offset + right)
        tolerance = 1e-10 * max(1., span)
        if sent_start + tolerance < generated_start or sent_end + tolerance < generated_end:
            raise PlannerError('FIFO_TIMING_INVALID', 'Данные не могут выйти до генерации')
        result.append({'start_s': generated_start, 'end_s': generated_end,
                       'sent_start_s': max(sent_start, generated_start), 'sent_end_s': max(sent_end, generated_end)})
    return result
