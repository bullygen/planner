"""Антенная сеть: локальная правка, уменьшенная GDS сетка и полный physical recheck.

Запуск: python tutorials/antenna/04_planning_window.py. Полная сеть — synthetic sandbox;
программа демонстрирует честную декомпозицию поиска, не реальные параметры антенн.
"""

import json

from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import MissionProject
from mission_planner.domain.plans import require_checked
from mission_planner.scenarios.antenna.antennaarray import demo_intent


def main():
    project = MissionProject(name="window-tutorial")
    intent = demo_intent(scan_count=4)
    project.add_item(intent)
    planner = MissionPlanner(project)
    original = planner.schedule(intent)
    require_checked(original)
    altered = planner.edit(original, changes=[{"action_id": "scan-1", "patch": {"start_s": 215.}}])
    repaired = planner.repair(altered, window_s=[120., 240.], goal_ids=["scan-1"])
    require_checked(repaired)
    fixed_before = [a.to_dict() for a in original.actions if a.goal_id != "scan-1"]
    fixed_after = [a.to_dict() for a in repaired.actions if a.goal_id != "scan-1"]
    return {"status": repaired.status, "search_window_s": repaired.diagnostics["search_window_s"],
            "original_grid_cells": original.diagnostics["gds_grid_cells"],
            "local_grid_cells": repaired.diagnostics["gds_grid_cells"], "outside_unchanged": fixed_before == fixed_after,
            "actions": [{"name": a.name, "start_s": a.start_s, "duration_s": a.duration_s} for a in repaired.actions]}


if __name__ == "__main__":
    print(json.dumps(main(), ensure_ascii=False, indent=2))
