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

    def __init__(self, used_bytes):
        self.queues = [deque([{'initial_bytes': float(value)}]) if value else deque() for value in used_bytes]
        self.disabled = set()
        self.losses = {}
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

    def consume(self, group, byte_count):
        """Прочитать подтверждённое C++ число байтов с начала FIFO, включая частичный участок."""
        queue = self.queues[group]
        remaining = byte_count
        while queue and remaining > 0:
            chunk = queue[0]
            initial = 'initial_bytes' in chunk
            rate = 0. if initial else math.fsum(c[2] for c in chunk['contributors'])
            size = chunk['initial_bytes'] if initial else (chunk['end_s']-chunk['start_s']) * rate
            take = min(remaining, size)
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

    def snapshot(self):
        """Однократный компактный результат; телеметрия не копирует историю очереди."""
        losses = [{'action_id': action, 'band': band, 'group_index': group, 'reason': reason,
                   'start_s': start, 'end_s': end}
                  for (action, band, group, reason), intervals in self.losses.items() for start, end in intervals]
        return {'storage_order': 'fifo', 'storage_disabled_groups': sorted(self.disabled),
                'storage_lost_buffered_bytes': list(self.lost_buffered),
                'storage_lost_unwritten_bytes': list(self.lost_unwritten),
                'storage_lost_initial_bytes': list(self.lost_initial), 'data_loss_intervals': losses,
                'storage_lineage': [[dict(chunk) for chunk in queue] for queue in self.queues]}


def stream_band(action, stream):
    """Одна полоса действия однозначна; смешанный поток обязан назвать свою полосу."""
    bands = action.parameters.get('bands', [])
    band = stream.get('band', bands[0] if len(bands) == 1 else None)
    if band is None or band not in bands:
        raise PlannerError('STORAGE_LINEAGE_INPUT_MISSING', 'Для FIFO/аппаратного отказа каждый recording_stream требует band из bands действия', action_id=action.name)
    return band
