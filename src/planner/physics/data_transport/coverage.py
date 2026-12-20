"""Покрытие записи адресными долями без удвоения одинаковых копий.

Каждая строка покрывает прямоугольник: время формирования × доля элемента
потока. Время поступления линейно зависит от времени формирования внутри
строки. Доли описывают непрерывную модель, а не реально закодированные пакеты.
"""

import math
from itertools import pairwise

from planner.errors import PlannerError


def _window(start, end):
    if (
        any(type(t) not in (int, float) or not math.isfinite(t) for t in (start, end))
        or start >= end
        or not math.isfinite(end - start)
    ):
        raise PlannerError("DELIVERY_RECEIPT_INVALID", "Нужен конечный непустой интервал формирования")


def _validated(rows):
    result = []
    for value in rows:
        row = dict(value)
        row.setdefault("fragment_start", 0.0)
        row.setdefault("fragment_end", 1.0)
        keys = ("start_s", "end_s", "received_start_s", "received_end_s", "fragment_start", "fragment_end")
        if (
            any(type(row.get(key)) not in (int, float) or not math.isfinite(row[key]) for key in keys)
            or not row["start_s"] < row["end_s"]
            or not 0 <= row["fragment_start"] < row["fragment_end"] <= 1
            or row["received_end_s"] < row["received_start_s"]
            or row["received_start_s"] < row["start_s"]
            or row["received_end_s"] < row["end_s"]
        ):
            raise PlannerError(
                "DELIVERY_RECEIPT_INVALID", "Нужны конечные причинные часы и доля потока внутри [0,1]"
            )
        result.append(row)
        _window(row["start_s"], row["end_s"])
        if not math.isfinite(row["received_end_s"] - row["received_start_s"]):
            raise PlannerError("DELIVERY_RECEIPT_INVALID", "Часы доставки вне численной области")
    return result


def union(intervals):
    """Объединить смежные и пересекающиеся интервалы."""
    result = []
    for start, end in sorted(intervals):
        if end <= start:
            continue
        if result and start <= result[-1][1]:
            result[-1][1] = max(result[-1][1], end)
        else:
            result.append([start, end])
    return result


def intersection(first, second):
    """Пересечение двух упорядоченных объединений интервалов за один проход."""
    result, a, b = [], 0, 0
    while a < len(first) and b < len(second):
        start, end = max(first[a][0], second[b][0]), min(first[a][1], second[b][1])
        if start < end:
            result.append([start, end])
        if first[a][1] <= second[b][1]:
            a += 1
        else:
            b += 1
    return result


def _fraction_cells(rows):
    edges = sorted({0.0, 1.0, *(row[key] for row in rows for key in ("fragment_start", "fragment_end"))})
    for left, right in pairwise(edges):
        yield [row for row in rows if row["fragment_start"] <= left and row["fragment_end"] >= right]


def received_intervals(rows, *, start_s, end_s, as_of_s):
    """Вернуть времена формирования, для которых к сроку собраны все доли.

    Дублирующие строки объединяются. Две половины становятся целой записью,
    две одинаковые первые половины не заменяют отсутствующую вторую.
    """
    if type(as_of_s) not in (int, float) or not math.isfinite(as_of_s):
        raise PlannerError("DELIVERY_RECEIPT_INVALID", "Нужен конечный срок проверки")
    _window(start_s, end_s)
    rows = _validated(rows)
    result = [[start_s, end_s]]
    for selected in _fraction_cells(rows):
        intervals = []
        for row in selected:
            if as_of_s < row["received_start_s"]:
                continue
            end = row["end_s"]
            if as_of_s < row["received_end_s"]:
                end = row["start_s"] + (as_of_s - row["received_start_s"]) / (
                    row["received_end_s"] - row["received_start_s"]
                ) * (row["end_s"] - row["start_s"])
            intervals.append([max(start_s, row["start_s"]), min(end_s, end)])
        result = intersection(result, union(intervals))
        if not result:
            break
    return result


def complete_receipt_time(rows, *, start_s, end_s):
    """Первый подтверждённый срок полного покрытия; None при недостающей доле.

    На каждой ячейке времени выбирается самый ранний из доступных путей.
    Все линейные часы не убывают, поэтому максимум достигается на правом
    конце ячейки. Медленная лишняя копия не задерживает готовность продукта.
    """
    _window(start_s, end_s)
    rows = _validated(rows)
    latest = None
    for selected in _fraction_cells(rows):
        edges, starts, stops = {start_s, end_s}, {}, {}
        for index, row in enumerate(selected):
            left, right = max(start_s, row["start_s"]), min(end_s, row["end_s"])
            if left >= right:
                continue
            edges.update((left, right))
            starts.setdefault(left, []).append(index)
            stops.setdefault(right, []).append(index)
        active = set()
        for left, right in pairwise(sorted(edges)):
            active.difference_update(stops.get(left, ()))
            active.update(starts.get(left, ()))
            if not active:
                return None
            arrivals = []
            for index in active:
                row = selected[index]
                fraction = (right - row["start_s"]) / (row["end_s"] - row["start_s"])
                arrivals.append(
                    row["received_start_s"] + fraction * (row["received_end_s"] - row["received_start_s"])
                )
            earliest = min(arrivals)
            latest = earliest if latest is None else max(latest, earliest)
    return latest
