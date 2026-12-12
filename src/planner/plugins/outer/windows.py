"""L1: явное распределение целей по временным окнам, независимо от домена."""

import math
from bisect import bisect_right
from copy import deepcopy
from operator import itemgetter

from planner.domain import MissionAllocation
from planner.domain.hierarchy import flatten_node
from planner.errors import PlannerError
from planner.domain.mission import allocation_hash


def containing_window(windows, start, end):
    """Найти единственное непересекающееся окно, содержащее весь интервал."""
    index = bisect_right(windows, start, key=itemgetter("start_s")) - 1
    if index >= 0 and start < end <= windows[index]["end_s"]:
        return windows[index]
    return None


def assign_window(window, scenario, previous, assignments, remaining):
    """Каждое окно получает уникальное имя, каждая свободная цель расходуется один раз."""
    start, end, step = window["start_s"], window["end_s"], window["quantum_s"]
    wid, ids = window["window_id"], window["goal_ids"]
    if (any(type(v) not in (int, float) or not math.isfinite(v) for v in (start, end, step))
            or not previous <= start < end <= scenario.horizon_s or step < scenario.time_quantum_s
            or any(abs(x - round(x)) > 1e-8 for x in (start / step, end / step, step / scenario.time_quantum_s))
            or not isinstance(wid, str) or not wid or wid in assignments or not isinstance(ids, list)):
        raise ValueError("window")
    for goal in ids:
        remaining.remove(goal)
    assignments[wid] = list(ids)
    return end


def window_allocation(intent, windows, assignments, *, name, configuration):
    """Закрепить назначение вместе с исходной программой и настройками L1."""
    allocation = MissionAllocation(name=name, intent=intent.clone(), windows=[deepcopy(w) for w in windows],
        assignments=assignments, status="ALLOCATED", configuration=configuration,
        summary={"scenario": intent.scenario.scenario, "window_count": len(windows),
                 "full_horizon_s": intent.scenario.horizon_s, "physical_execution_confirmed": False})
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
    scenario = intent.scenario
    if not isinstance(windows, list) or not windows:
        raise PlannerError("WINDOW_ALLOCATION_INVALID", "Задайте непустой список окон")
    if any(not isinstance(w, dict) or type(w.get("start_s")) not in (int, float)
           or not math.isfinite(w["start_s"]) for w in windows):
        raise PlannerError("WINDOW_ALLOCATION_INVALID", "Каждое окно должно содержать конечный start_s")
    goals = {g.name for g in intent.goals.get_items()}
    fixed = {goal for placement in intent.blocks for goal in placement.goal_map.values()}
    remaining = goals - fixed
    ordered = sorted(windows, key=lambda w: w["start_s"])
    assignments, previous = {}, 0.
    try:
        for window in ordered:
            previous = assign_window(window, scenario, previous, assignments, remaining)
    except (KeyError, TypeError, ValueError) as error:
        raise PlannerError("WINDOW_ALLOCATION_INVALID", "Окнам нужны уникальные ID/цели, непересекающиеся интервалы и совместимая сетка") from error
    if previous != scenario.horizon_s or remaining or not fixed <= goals:
        raise PlannerError("WINDOW_ALLOCATION_INVALID", "Назначьте все цели и проверьте конец горизонта последним окном")
    for placement in intent.blocks:
        actions = flatten_node(placement.node)
        end = placement.start_s + max(a.get_end_s() for a in actions)
        window = containing_window(ordered, placement.start_s, end)
        if window is None or placement.node.mode not in {"FROZEN", "REFERENCE"}:
            raise PlannerError("WINDOW_ALLOCATION_INVALID", "Входной frozen блок должен целиком помещаться в одно окно")
    return window_allocation(intent, ordered, assignments, name=f"session-{intent.name}",
        configuration={"allocator": "explicit_windows", "objective": "user_supplied_assignment"})
