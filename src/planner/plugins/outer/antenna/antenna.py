"""L1 только antennaarray: разбиение кандидатов на последовательные окна.

Это декодирование временных намерений, не оценка науки и не обещание
видимости. Выбор источников/станций делает L1; допустимость и ПВЗ — L2–L4.
Модель ресурсов КА и годовой MILP Single Dish здесь не используются.
"""

import math
from copy import deepcopy

from planner.domain import MissionAllocation
from planner.domain.mission import allocation_hash
from planner.errors import PlannerError


def allocate_antenna(intent, *, windows=None, window_duration_s=None, max_windows=10000):
    """Назначить каждый ScanIntent окну явно либо по preferred_start_s.

    Без preferred start автоматический режим требует, чтобы весь допустимый
    диапазон цели лежал в одном окне. Неоднозначный выбор не заменяется
    эвристикой. Свободная оптимизация внутри окон остаётся задачей GDS.
    """
    scenario = intent.scenario
    if (scenario.scenario != "antennaarray" or intent.initial_schedule is not None
            or intent.blocks or scenario.config.get("past_until_s", 0)):
        raise PlannerError("ANTENNA_WINDOWS_INVALID", "Нужна новая антенная задача; прошлое продолжайте через MissionProgress")
    if windows is None and window_duration_s is None:
        window_duration_s = scenario.horizon_s
    if (windows is not None and window_duration_s is not None) or type(max_windows) is not int or not 1 <= max_windows <= 10000:
        raise PlannerError("ANTENNA_WINDOWS_INVALID", "Укажите windows либо window_duration_s; max_windows от 1 до 10000")
    quantum = scenario.time_quantum_s
    def aligned(value):
        return type(value) in (int, float) and math.isfinite(value) and abs(value / quantum - round(value / quantum)) < 1e-8
    goals = {g.name: g for g in intent.goals.get_items()}
    if any(g.kind != "science_scan" for g in goals.values()):
        raise PlannerError("ANTENNA_WINDOWS_INVALID", "Антенные окна принимают сетевые science_scan")
    if windows is None:
        if not aligned(window_duration_s) or window_duration_s < quantum:
            raise PlannerError("ANTENNA_WINDOWS_INVALID", "Длина окна должна быть положительной и лежать на сетке")
        count = math.ceil(scenario.horizon_s / window_duration_s)
        if count > max_windows:
            raise PlannerError("COMPUTE_BUDGET", "Превышен max_windows")
        windows = [{"window_id": f"antenna-{i:04d}", "start_s": i * window_duration_s,
                    "end_s": min((i + 1) * window_duration_s, scenario.horizon_s),
                    "quantum_s": quantum, "goal_ids": []} for i in range(count)]
        preferred = intent.decisions.get("preferred_starts_s", {})
        for goal in goals.values():
            if goal.name in preferred:
                start = preferred[goal.name]
                if not aligned(start) or not 0 <= start <= scenario.horizon_s - goal.duration_s:
                    raise PlannerError("ANTENNA_WINDOWS_INVALID", "Начальное время скана вне сетки/горизонта", goal_id=goal.name)
                eligible = [w for w in windows if w["start_s"] <= start < w["end_s"]]
            elif not goal.windows and len(windows) == 1:
                eligible = windows
            else:
                eligible = [w for w in windows if goal.windows and all(
                    w["start_s"] <= interval.start_s and interval.end_s <= w["end_s"] for interval in goal.windows)]
            if len(eligible) != 1:
                raise PlannerError("ANTENNA_WINDOW_ASSIGNMENT_REQUIRED", "Задайте preferred_starts_s или явное назначение windows", goal_id=goal.name)
            eligible[0]["goal_ids"].append(goal.name)
    if not isinstance(windows, list) or not windows or len(windows) > max_windows:
        raise PlannerError("ANTENNA_WINDOWS_INVALID", "Список окон пуст или превышает max_windows")
    previous, seen, assigned, ordered = 0., set(), set(), []
    for raw in windows:
        try:
            window = deepcopy(raw)
            start, end, step = (window[key] for key in ("start_s", "end_s", "quantum_s"))
            wid, ids = window["window_id"], window["goal_ids"]
            if (not all(aligned(v) for v in (start, end, step)) or step < quantum
                    or start != previous or not start < end <= scenario.horizon_s
                    or any(abs(v / step - round(v / step)) > 1e-8 for v in (start, end))
                    or not isinstance(wid, str) or not wid or wid in seen
                    or not isinstance(ids, list) or any(not isinstance(g, str) for g in ids)
                    or len(ids) != len(set(ids)) or set(ids) - goals.keys() or set(ids) & assigned):
                raise ValueError("window")
        except (TypeError, KeyError, ValueError) as error:
            raise PlannerError("ANTENNA_WINDOWS_INVALID", "Окна должны покрывать горизонт по порядку, без повторов целей и с совместимой сеткой") from error
        for gid in ids:
            goal = goals[gid]
            if end - start < goal.duration_s or goal.windows and not any(
                    min(end, t.end_s) - max(start, t.start_s) >= goal.duration_s for t in goal.windows):
                raise PlannerError("ANTENNA_WINDOWS_INVALID", "Цель не помещается в назначенное окно", goal_id=gid)
            preferred = intent.decisions.get("preferred_starts_s", {}).get(gid)
            if preferred is not None and not start <= preferred <= end - goal.duration_s:
                raise PlannerError("ANTENNA_WINDOWS_INVALID", "Preferred start должен помещать весь скан в одно окно", goal_id=gid)
        cells = len(ids) * round((end - start) / step)
        if cells > scenario.config.get("max_gds_grid_cells", 2_000_000):
            raise PlannerError("COMPUTE_BUDGET", "Окно превышает max_gds_grid_cells", window_id=wid, grid_cells=cells)
        previous = end; seen.add(wid); assigned.update(ids); ordered.append(window)
    if previous != scenario.horizon_s or assigned != goals.keys():
        raise PlannerError("ANTENNA_WINDOWS_INVALID", "Нужно назначить все цели и покрыть конец горизонта")
    allocation = MissionAllocation(name=f"antenna-windows-{intent.name}", intent=intent.clone(), windows=ordered,
        assignments={w["window_id"]: list(w["goal_ids"]) for w in ordered}, status="ALLOCATED",
        configuration={"allocator": "antenna_windows", "window_duration_s": window_duration_s,
                       "max_windows": max_windows, "assignment": "explicit" if window_duration_s is None else "time_intent"},
        summary={"scenario": "antennaarray", "window_count": len(ordered),
                 "full_horizon_s": scenario.horizon_s, "physical_execution_confirmed": False})
    allocation.summary["allocation_hash"] = allocation_hash(allocation)
    return allocation
