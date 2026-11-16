"""L1: явное распределение целей по временным окнам, независимо от домена."""

import math
from copy import deepcopy

from mission_planner.domain import MissionAllocation
from mission_planner.domain.hierarchy import flatten_node
from mission_planner.errors import PlannerError
from mission_planner.domain.mission import allocation_hash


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
    goals = {g.name: g for g in intent.goals.get_items()}
    fixed = {goal for placement in intent.blocks for goal in placement.goal_map.values()}
    seen, used, previous, ordered = set(), set(), 0., []
    for raw in sorted(windows, key=lambda w: w.get("start_s", -1.)):
        try:
            window = deepcopy(raw)
            start, end, quantum = (window[k] for k in ("start_s", "end_s", "quantum_s"))
            ids, wid = window["goal_ids"], window["window_id"]
            if (any(type(v) not in (int, float) or not math.isfinite(v) for v in (start, end, quantum))
                    or not previous <= start < end <= scenario.horizon_s or quantum < scenario.time_quantum_s
                    or any(abs(x - round(x)) > 1e-8 for x in (start / quantum, end / quantum, quantum / scenario.time_quantum_s))
                    or not isinstance(wid, str) or not wid or wid in seen
                    or not isinstance(ids, list) or any(not isinstance(g, str) for g in ids)
                    or len(ids) != len(set(ids)) or set(ids) - goals.keys() or set(ids) & (used | fixed)):
                raise ValueError("window")
        except (KeyError, TypeError, ValueError) as error:
            raise PlannerError("WINDOW_ALLOCATION_INVALID", "Окнам нужны уникальные ID/цели, непересекающиеся интервалы и совместимая сетка") from error
        seen.add(wid); used.update(ids); previous = end
        ordered.append(window)
    if previous != scenario.horizon_s or used | fixed != goals.keys():
        raise PlannerError("WINDOW_ALLOCATION_INVALID", "Назначьте все цели и проверьте конец горизонта последним окном")
    for placement in intent.blocks:
        actions = flatten_node(placement.node)
        end = placement.start_s + max(a.get_end_s() for a in actions)
        window = next((w for w in ordered if w["start_s"] <= placement.start_s < end <= w["end_s"]), None)
        if window is None or placement.node.mode not in {"FROZEN", "REFERENCE"}:
            raise PlannerError("WINDOW_ALLOCATION_INVALID", "Входной frozen блок должен целиком помещаться в одно окно")
    allocation = MissionAllocation(name=f"session-{intent.name}", intent=intent.clone(), windows=ordered,
        assignments={w["window_id"]: list(w["goal_ids"]) for w in ordered}, status="ALLOCATED",
        configuration={"allocator": "explicit_windows", "objective": "user_supplied_assignment"},
        summary={"scenario": scenario.scenario, "window_count": len(ordered),
                 "full_horizon_s": scenario.horizon_s, "physical_execution_confirmed": False})
    allocation.summary["allocation_hash"] = allocation_hash(allocation)
    return allocation
