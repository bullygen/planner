"""L3 spacecraft/svlbi: происхождение данных в семи независимых FIFO SSD.

Используется та же непрерывная модель потока, что и в storage_step: потоки,
пишущие одновременно, мультиплексируются пропорционально своим скоростям.
Очередь хранит интервалы постоянной скорости, не байты и не временные отсчёты.
Чтение удаляет самый ранний префикс интервала. Это учёт данных, не модель FEC.
"""

from collections import deque
import math

from mission_planner.errors import PlannerError


class StorageLineage:
    """Очередь каждой группы и объединённые маски потерянных интервалов."""

    def __init__(self, used_bytes, *, delivery_clock=None):
        self.queues = [deque([{'initial_bytes': float(value)}]) if value else deque() for value in used_bytes]
        self.disabled = set()
        self.losses = {}
        self.deliveries = {}
        self.delivery_events = {}
        self.receiver_events = {}
        self.receiver_initial_events = {}
        self.initial_consumed = [0.] * len(used_bytes)
        self.delivery_clock = dict(delivery_clock or {'status': 'UNKNOWN', 'receiver_id': None,
                                                     'latency_s': None, 'reason': 'delivery_clock_not_configured'})
        self.lost_buffered = [0.] * len(used_bytes)
        self.lost_unwritten = [0.] * len(used_bytes)
        self.lost_initial = [0.] * len(used_bytes)

    def _lose(self, group, start, end, contributors, reason):
        """Объединять соседние интервалы одного действия/полосы/причины."""
        for action, band, rate in contributors:
            key = (action, band, group, reason)
            intervals = self.losses.setdefault(key, [])
            if intervals and start <= intervals[-1][1]:
                intervals[-1][1] = max(end, intervals[-1][1])
            else:
                intervals.append([start, end])

    def fail(self, groups):
        """Содержимое исчезает один раз; предыстория без ID остаётся без ID."""
        for group in groups:
            if group in self.disabled:
                continue
            self.disabled.add(group)
            for chunk in self.queues[group]:
                if 'initial_bytes' in chunk:
                    self.lost_initial[group] += chunk['initial_bytes']
                    self.lost_buffered[group] += chunk['initial_bytes']
                else:
                    self.lost_buffered[group] += (chunk['end_s']-chunk['start_s']) * math.fsum(c[2] for c in chunk['contributors'])
                    self._lose(group, chunk['start_s'], chunk['end_s'], chunk['contributors'], 'buffer_destroyed')
            self.queues[group].clear()

    def append(self, group, start, end, contributors):
        """Добавить один мультиплексированный участок; исправные группы не перенаправляются."""
        contributors = tuple(sorted(c for c in contributors if c[2] > 0))
        if not contributors:
            return
        if group in self.disabled:
            self.lost_unwritten[group] += (end-start) * math.fsum(c[2] for c in contributors)
            self._lose(group, start, end, contributors, 'write_unavailable')
            return
        queue = self.queues[group]
        if queue and queue[-1].get('end_s') == start and queue[-1].get('contributors') == contributors:
            queue[-1]['end_s'] = end
        else:
            queue.append({'start_s': start, 'end_s': end, 'contributors': contributors})

    def _save_delivery_event(self, key, record, *, collection=None):
        """Merge contiguous equal affine maps; storage is independent of the step grid."""
        entries = (self.delivery_events if collection is None else collection).setdefault(key, [])
        if entries:
            previous = entries[-1]
            duration, old_duration = record['end_s'] - record['start_s'], previous['end_s'] - previous['start_s']
            same = previous['end_s'] == record['start_s'] and math.isclose(
                previous['bytes'] / old_duration, record['bytes'] / duration, rel_tol=1e-12, abs_tol=0.)
            for prefix in ('sent', 'received'):
                left, right = prefix + '_start_s', prefix + '_end_s'
                if previous[left] is None or record[left] is None:
                    same = same and previous[left] is record[left]
                else:
                    same = same and previous[right] == record[left] and math.isclose(
                        (previous[right] - previous[left]) / old_duration,
                        (record[right] - record[left]) / duration, rel_tol=1e-10, abs_tol=1e-12)
            if same:
                previous.update(end_s=record['end_s'], sent_end_s=record['sent_end_s'], received_end_s=record['received_end_s'],
                                bytes=previous['bytes'] + record['bytes'])
                return
        entries.append(record)

    def consume(self, group, byte_count, *, timing=None, routes=None):
        """Прочитать подтверждённое C++ число байтов с начала FIFO, включая частичный участок."""
        queue = self.queues[group]
        remaining = byte_count
        while queue and remaining > 0:
            chunk = queue[0]
            initial = 'initial_bytes' in chunk
            rate = 0. if initial else math.fsum(c[2] for c in chunk['contributors'])
            size = chunk['initial_bytes'] if initial else (chunk['end_s']-chunk['start_s']) * rate
            take = min(remaining, size)
            if initial and take > 0:
                for route in routes or ():
                    self._save_initial_receiver_event(group, take, byte_count - remaining, timing, route)
                self.initial_consumed[group] += take
            if not initial and take > 0:
                end = chunk['end_s'] if take == size else chunk['start_s'] + take / rate
                if timing is None:
                    segments = [{'start_s': chunk['start_s'], 'end_s': end, 'sent_start_s': None, 'sent_end_s': None}]
                else:
                    from mission_planner.physics.data_transport.fluid_fifo import fifo_departure_segments
                    segments = fifo_departure_segments(generated_start_s=chunk['start_s'], generated_end_s=end,
                        chunk_rate_bytes_s=rate, consumed_before_bytes=byte_count - remaining, **timing)
                by_band = {}
                for action, band, _ in chunk['contributors']:
                    intervals = self.deliveries.setdefault((action, band, group), [])
                    if intervals and chunk['start_s'] <= intervals[-1][1]:
                        intervals[-1][1] = max(end, intervals[-1][1])
                    else:
                        intervals.append([chunk['start_s'], end])
                for action, band, contribution in chunk['contributors']:
                    by_band[action, band] = by_band.get((action, band), 0.) + contribution
                for (action, band), contribution in by_band.items():
                    for segment in segments:
                        latency = self.delivery_clock.get('latency_s') if self.delivery_clock.get('status') == 'VALID' else None
                        received = [segment[key] + latency if latency is not None and segment[key] is not None else None
                                    for key in ('sent_start_s', 'sent_end_s')]
                        if any(value is not None and not math.isfinite(value) for value in received):
                            raise PlannerError('FIFO_TIMING_RANGE', 'Время поступления вне конечного диапазона')
                        self._save_delivery_event((action, band, group), {**segment,
                            'received_start_s': received[0], 'received_end_s': received[1],
                            'bytes': (segment['end_s'] - segment['start_s']) * contribution})
                        for route in routes or ():
                            self._save_receiver_event(action, band, group, segment, contribution, route)
            if take == size:
                queue.popleft()
            elif initial:
                chunk['initial_bytes'] -= take
            else:
                chunk['start_s'] += take/rate
            remaining -= take
        # Только floating-point округление; нехватку учтённого объёма не скрывать.
        if remaining > 1e-10 * max(1., byte_count):
            raise PlannerError('STORAGE_LINEAGE_INVALID', 'Чтение превысило содержимое FIFO')

    @staticmethod
    def _route_fraction(route):
        """Известная доля не исчезает при неизвестном адресе или времени прихода."""
        left, right = route['fragment_start'], route['fragment_end']
        fraction = 1.
        if route['routing_status'] not in ('KNOWN', 'UNKNOWN'):
            raise PlannerError('STORAGE_ROUTE_INVALID', 'Нужно явное состояние распределения')
        if left is not None or right is not None or route['routing_status'] == 'KNOWN':
            if (any(type(x) not in (int, float) or not math.isfinite(x) for x in (left, right)) or
                    not 0 <= left < right <= 1.):
                raise PlannerError('STORAGE_ROUTE_INVALID', 'Нужна непустая доля исходного потока внутри [0,1]')
            fraction = right - left
        latency = route['latency_s']
        if latency is not None and (type(latency) not in (int, float) or not math.isfinite(latency) or latency < 0):
            raise PlannerError('DELIVERY_CLOCK_INVALID', 'Нужна конечная неотрицательная длительность транспорта')
        return fraction

    def _save_receiver_event(self, action, band, group, segment, contribution, route):
        """Сохранить адресные доли; две копии имеют один диапазон исходных данных."""
        left, right = route['fragment_start'], route['fragment_end']
        fraction = self._route_fraction(route)
        latency = route['latency_s']
        received = [segment[key] + latency if latency is not None and segment[key] is not None else None
                    for key in ('sent_start_s', 'sent_end_s')]
        if any(value is not None and not math.isfinite(value) for value in received):
            raise PlannerError('FIFO_TIMING_RANGE', 'Время адресной доставки вне численной области')
        possible = route.get('possible_receiver_ids')
        key = (action, band, group, route['station_id'], route['receiver_id'], route['channel_id'],
               route['transmission_action_id'], left, right, route['routing_status'], route.get('reason'),
               tuple(possible) if possible is not None else None)
        record = {**segment, **route, 'received_start_s': received[0], 'received_end_s': received[1],
                  'bytes': (segment['end_s'] - segment['start_s']) * contribution * fraction}
        self._save_delivery_event(key, record, collection=self.receiver_events)

    def _save_initial_receiver_event(self, group, amount, consumed_before, timing, route):
        """Учесть переданные исходные байты, не назначая им выдуманное наблюдение."""
        begin = self.initial_consumed[group]
        end = begin + amount
        sent = [None, None]
        if timing is not None:
            rate = timing['service_bytes_s']
            if not math.isfinite(rate) or rate <= 0:
                raise PlannerError('FIFO_TIMING_INVALID', 'Переданные исходные данные требуют положительного обслуживания')
            sent = [timing['start_s'] + value / rate for value in (consumed_before, consumed_before + amount)]
        fraction = self._route_fraction(route)
        latency = route['latency_s']
        received = [value + latency if value is not None and latency is not None else None for value in sent]
        if any(value is not None and not math.isfinite(value) for value in [*sent, *received]):
            raise PlannerError('FIFO_TIMING_RANGE', 'Время передачи исходных данных вне численной области')
        possible = route.get('possible_receiver_ids')
        key = (group, route['station_id'], route['receiver_id'], route['channel_id'], route['transmission_action_id'],
               route['fragment_start'], route['fragment_end'], route['routing_status'], route.get('reason'),
               tuple(possible) if possible is not None else None)
        record = {**route, 'group_index': group, 'initial_start_byte': begin, 'initial_end_byte': end,
                  'sent_start_s': sent[0], 'sent_end_s': sent[1],
                  'received_start_s': received[0], 'received_end_s': received[1], 'bytes': amount * fraction,
                  'source_identity': 'initial_unknown'}
        entries = self.receiver_initial_events.setdefault(key, [])
        same = bool(entries) and entries[-1]['initial_end_byte'] == begin
        if same:
            old = entries[-1]
            for prefix in ('sent', 'received'):
                a, b = prefix + '_start_s', prefix + '_end_s'
                if old[a] is None or record[a] is None:
                    same = same and old[a] is record[a]
                else:
                    same = same and old[b] == record[a] and math.isclose(
                        (old[b] - old[a]) / (old['initial_end_byte'] - old['initial_start_byte']),
                        (record[b] - record[a]) / amount, rel_tol=1e-10, abs_tol=1e-12)
        if same:
            previous = entries[-1]
            previous.update(initial_end_byte=end, sent_end_s=sent[1], received_end_s=received[1], bytes=previous['bytes'] + record['bytes'])
        else:
            entries.append(record)

    def snapshot(self):
        """Однократный компактный результат; телеметрия не копирует историю очереди."""
        losses = [{'action_id': action, 'band': band, 'group_index': group, 'reason': reason,
                   'start_s': start, 'end_s': end}
                  for (action, band, group, reason), intervals in self.losses.items() for start, end in intervals]
        return {'storage_order': 'fifo', 'storage_disabled_groups': sorted(self.disabled),
                'storage_lost_buffered_bytes': list(self.lost_buffered),
                'storage_lost_unwritten_bytes': list(self.lost_unwritten),
                'storage_lost_initial_bytes': list(self.lost_initial), 'data_loss_intervals': losses,
                'storage_lineage': [[dict(chunk) for chunk in queue] for queue in self.queues],
                'data_delivery_scope': 'unique_FIFO_readout; ground_availability_requires_known_delivery_clock',
                'data_delivery_clock': dict(self.delivery_clock),
                'data_delivery_events': [{'action_id': action, 'band': band, 'group_index': group, **record}
                    for (action, band, group), records in self.delivery_events.items() for record in records],
                'data_receiver_events': [{'action_id': key[0], 'band': key[1], 'group_index': key[2], **record}
                    for key, records in self.receiver_events.items() for record in records],
                'data_receiver_initial_events': [dict(row) for rows in self.receiver_initial_events.values() for row in rows],
                'data_delivery_intervals': [
                    {'action_id': action, 'band': band, 'group_index': group, 'start_s': start, 'end_s': end}
                    for (action, band, group), intervals in self.deliveries.items() for start, end in intervals]}


def stream_band(action, stream):
    """Одна полоса действия однозначна; смешанный поток обязан назвать свою полосу."""
    bands = action.parameters.get('bands', [])
    band = stream.get('band', bands[0] if len(bands) == 1 else None)
    if band is None or band not in bands:
        raise PlannerError('STORAGE_LINEAGE_INPUT_MISSING', 'Для FIFO/аппаратного отказа каждый recording_stream требует band из bands действия', action_id=action.name)
    return band
