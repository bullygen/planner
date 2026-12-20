"""L1 только antennaarray: разбиение кандидатов на последовательные окна.

Это декодирование временных намерений, не оценка науки и не обещание
видимости. Выбор источников/станций делает L1; допустимость и ПВЗ — L2–L4.
Модель ресурсов КА и годовой MILP Single Dish здесь не используются.
"""

import math

from planner.errors import PlannerError
from planner.plugins.outer.windows import assign_window, containing_window, window_allocation
from planner.ports.schema import finite_number


def allocate_antenna(intent, *, windows=None, window_duration_s=None, max_windows=10000):
    """Распределить сканы по заданным окнам доступности или явному списку целей."""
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
        return finite_number(value) and abs(value / quantum - round(value / quantum)) < 1e-8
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
        for goal in goals.values():
            if goal.windows:
                window = containing_window(windows, min(t.start_s for t in goal.windows),
                                           max(t.end_s for t in goal.windows))
            else:
                window = windows[0] if count == 1 else None
            if window is None:
                raise PlannerError("ANTENNA_WINDOW_ASSIGNMENT_REQUIRED", "Задайте доступность цели в одном окне или назначьте её окну в списке windows", goal_id=goal.name)
            window["goal_ids"].append(goal.name)
    if not isinstance(windows, list) or not windows or len(windows) > max_windows:
        raise PlannerError("ANTENNA_WINDOWS_INVALID", "Список окон пуст или превышает max_windows")
    assignments, remaining, previous = {}, set(goals), 0.
    for window in windows:
        try:
            end = assign_window(window, scenario, previous, assignments, remaining)
            start, step = window["start_s"], window["quantum_s"]
            if start != previous or not all(aligned(v) for v in (start, end, step)):
                raise ValueError("window")
        except (TypeError, KeyError, ValueError) as error:
            raise PlannerError("ANTENNA_WINDOWS_INVALID", "Окна должны покрывать горизонт по порядку, без повторов целей и с совместимой сеткой") from error
        ids = window["goal_ids"]
        for gid in ids:
            goal = goals[gid]
            if end - start < goal.duration_s or goal.windows and not any(
                    min(end, t.end_s) - max(start, t.start_s) >= goal.duration_s for t in goal.windows):
                raise PlannerError("ANTENNA_WINDOWS_INVALID", "Цель не помещается в назначенное окно", goal_id=gid)
        cells = len(ids) * round((end - start) / step)
        if cells > scenario.config.get("max_gds_grid_cells", 2_000_000):
            raise PlannerError("COMPUTE_BUDGET", "Окно превышает max_gds_grid_cells", window_id=window["window_id"], grid_cells=cells)
        previous = end
    if previous != scenario.horizon_s or remaining:
        raise PlannerError("ANTENNA_WINDOWS_INVALID", "Нужно назначить все цели и покрыть конец горизонта")
    return window_allocation(intent, windows, assignments, name=f"antenna-windows-{intent.name}",
        configuration={"allocator": "antenna_windows", "window_duration_s": window_duration_s,
                       "max_windows": max_windows, "assignment": "explicit" if window_duration_s is None else "time_intent"})
