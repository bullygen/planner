"""L1: явное распределение целей по временным окнам, независимо от домена."""

from bisect import bisect_right
from copy import deepcopy
from operator import itemgetter

from planner.domain import MissionAllocation
from planner.domain.hierarchy import flatten_node
from planner.errors import PlannerError
from planner.domain.mission import allocation_hash
from planner.ports.schema import finite_number


def containing_window(windows, start, end):
    """Найти единственное непересекающееся окно, содержащее весь интервал."""
    index = bisect_right(windows, start, key=itemgetter("start_s")) - 1
    if index >= 0 and start < end <= windows[index]["end_s"]:
        return windows[index]
    return None


def assigned_windows(intent, windows, *, contiguous=False):
    """Каждое окно получает уникальное имя, каждая свободная цель расходуется один раз."""
    snapshot = intent.snapshot
    quantum = snapshot.time_quantum_s
    fixed = {goal for placement in intent.blocks for goal in placement.goal_map.values()}
    goals = intent.goals.get_all().keys()
    window_ids, remaining, previous = set(), goals - fixed, 0.
    for window in windows:
        row = window if isinstance(window, dict) else {}
        start, end, step, wid, ids = map(row.get, ("start_s", "end_s", "quantum_s", "window_id", "goal_ids"))
        if (any(not finite_number(v) for v in (start, end, step))
                or not previous <= start < end <= snapshot.horizon_s or step < quantum
                or any(abs(x - round(x)) > 1e-8 for x in (start / step, end / step, step / quantum))
                or not isinstance(wid, str) or not wid or wid in window_ids or not isinstance(ids, list)
                or any(not isinstance(key, str) or key not in remaining for key in ids) or len(set(ids)) != len(ids)
                or contiguous and (start != previous or any(abs(x / quantum - round(x / quantum)) >= 1e-8
                                                            for x in (start, end, step)))):
            if contiguous:
                raise PlannerError("ANTENNA_WINDOWS_INVALID", "Покройте горизонт по порядку, без повторов целей, на сетке")
            raise PlannerError("WINDOW_ALLOCATION_INVALID", "Проверьте сетку, пересечения окон, уникальность ID и целей")
        remaining.difference_update(ids)
        window_ids.add(wid)
        previous = end
        yield window
    if previous != snapshot.horizon_s or remaining or not fixed <= goals:
        if contiguous:
            raise PlannerError("ANTENNA_WINDOWS_INVALID", "Нужно назначить все цели и покрыть конец горизонта")
        raise PlannerError("WINDOW_ALLOCATION_INVALID", "Назначьте все цели и проверьте конец горизонта последним окном")


def window_allocation(intent, windows, *, name, configuration):
    """Закрепить назначение вместе с исходной программой и настройками L1."""
    allocation = MissionAllocation(name=name, intent=intent.clone(), windows=deepcopy(windows),
        status="ALLOCATED", configuration=configuration,
        summary={'domain': intent.snapshot.domain, "window_count": len(windows),
                 "full_horizon_s": intent.snapshot.horizon_s, "physical_execution_confirmed": False})
    allocation.summary["allocation_hash"] = allocation_hash(allocation)
    return allocation


def allocate_windows(intent, windows):
    """Назначить каждую цель одному окну; состояние L3 переносится полным prefix.

    Окна содержат window_id/start_s/end_s/quantum_s/goal_ids. Пользователь
    выбирает длительности, цели и число окон. Неделимые составные действия
    задаются обычными frozen blocks, а не скрытой группировкой по типу опыта.
    """
    if intent.initial_schedule is not None:
        raise PlannerError("WINDOW_ALLOCATION_INVALID", "Начальные старты задайте в decisions")
    if (not isinstance(windows, list) or not windows
            or any(not isinstance(w, dict) or not finite_number(w.get("start_s")) for w in windows)):
        raise PlannerError("WINDOW_ALLOCATION_INVALID", "Задайте непустой список окон с конечным start_s")
    ordered = list(assigned_windows(intent, sorted(windows, key=itemgetter("start_s"))))
    for placement in intent.blocks:
        actions = flatten_node(placement.node)
        end = placement.start_s + max(a.get_end_s() for a in actions)
        window = containing_window(ordered, placement.start_s, end)
        if window is None or placement.node.mode not in {"FROZEN", "REFERENCE"}:
            raise PlannerError("WINDOW_ALLOCATION_INVALID", "Входной frozen блок должен целиком помещаться в одно окно")
    return window_allocation(intent, ordered, name=f"session-{intent.name}",
        configuration={"allocator": "explicit_windows", "objective": "user_supplied_assignment"})
