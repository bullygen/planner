"""Самостоятельная программа из двух временных окон, GDS и реального SOAP.

Один и тот же механизм подходит для антенн и аппаратов: поменяйте физические
входы, цели и L3. В этом файле выбран короткий опыт аппарата с двумя точками.
Длинный календарь задаётся собственными окнами; размер не зашит в алгоритм.
"""
import argparse
import json
from pathlib import Path
from planner import MissionPlanner
from planner.domain import MissionProject

from planner.presets.spacecraft import build_spacecraft_input


def run_example(output):
    intent = build_spacecraft_input(scan_count=2, exposure_s=4.)
    intent.name = "two-user-windows"
    intent.snapshot.profile.scheduler = "windowed_gds"
    # Времена отсчитываются в SI-секундах от единой эпохи. L3 сохраняет
    # причинную историю энергии/маховиков между окнами, не сбрасывает аппарат.
    intent.snapshot.config["session_windows"] = [
        {"window_id": "first", "start_s": 0., "end_s": 7., "quantum_s": 1., "goal_ids": ["point-0"]},
        {"window_id": "second", "start_s": 7., "end_s": 14., "quantum_s": 1., "goal_ids": ["point-1"]},
    ]
    project = MissionProject(name="window-example")
    project.add_item(intent)
    planner = MissionPlanner(project)
    plan = planner.schedule(intent)
    execution = planner.simulate(plan)
    assert execution.success
    report = plan.diagnostics["session_windows"]
    assert report["status"] == "REFINED" and report["validated_until_s"] == 14.
    assert len(report["history"]) == 2
    assert {a.goal_id for a in plan.actions if a.kind == "point"} == {"point-0", "point-1"}
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(project.to_dict(), ensure_ascii=False, indent=2))
    print(json.dumps(report, ensure_ascii=False))
    return project


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("build/window-example.json"))
    run_example(parser.parse_args().output)
