"""Измените время одного скана и проверьте весь план антенной сети.

Выполните python tutorials/antenna/03_planning_window.py.
GDS ищет время скана внутри окна. Сравните размер сетки и действия вне окна.
Координаты станций и параметры приводов заданы для учебного примера.
"""

import json

from planner import MissionPlanner
from planner.domain import MissionProject
from planner.domain.plans import require_checked
from planner.presets.antenna import build_antenna_input


def main():
    project = MissionProject(name="window-tutorial")
    intent = build_antenna_input(scan_count=4)
    project.add_item(intent)
    planner = MissionPlanner(project)
    original = planner.schedule(intent)
    require_checked(original)
    ordered = sorted(original.actions, key=lambda a: a.start_s)
    i = next(i for i, action in enumerate(ordered) if action.goal_id == "scan-1")
    scan = ordered[i]
    left = ordered[i-1].get_end_s() if i else 0.
    right = scan.get_end_s()
    # Запрашиваем более ранний старт. После правой границы антенны уже
    # переходят к следующей цели по проверенному исходному расписанию.
    shifted = max(left, scan.start_s - original.snapshot.time_quantum_s)
    altered = planner.edit(original, changes=[{"action_id": scan.name, "patch": {"start_s": shifted}}])
    repaired = planner.repair(altered, window_s=[left, right], goal_ids=[scan.goal_id])
    require_checked(repaired)
    fixed_before = [a.to_dict() for a in original.actions if a.goal_id != "scan-1"]
    fixed_after = [a.to_dict() for a in repaired.actions if a.goal_id != "scan-1"]
    return {"status": repaired.status, "search_window_s": repaired.diagnostics["search_window_s"],
            "original_grid_cells": original.diagnostics["gds_grid_cells"],
            "local_grid_cells": repaired.diagnostics["gds_grid_cells"], "outside_unchanged": fixed_before == fixed_after,
            "actions": [{"name": a.name, "start_s": a.start_s, "duration_s": a.duration_s} for a in repaired.actions]}


if __name__ == "__main__":
    print(json.dumps(main(), ensure_ascii=False, indent=2))
