"""Выбор параметров общего опыта с повторной подготовкой и реальными L2/L3.

Учебная сеть антенн: длительность наблюдения и время успокоения привода.
Научная генерация выключена; показатели описывают расписание, не качество РСДБ.
"""

import argparse
import json
from pathlib import Path

from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import Goals, MissionProject
from mission_planner.plugins.experiment.system_search_tasks import design_candidate
from mission_planner.scenarios.antenna.antennaarray import demo_intent
from mission_planner.scenarios.composition import compose_experiment


def make_experiment(directory):
    """Подготовить исходную сеть и общую программу без запуска вычислений."""
    physical = demo_intent(scan_count=1)
    physical.name = "network-input"
    physical.goals = Goals(name="physical-input")
    components = [{"id": "target", "title": "Учебный источник", "kind": "sky_source", "roles": ["target"]}]
    bindings = [{"component_id": "target", "input_ref": physical.name, "object_id": "source:source-0"}]
    participants = []
    for station in physical.scenario.config["stations"]:
        identity = station["station_id"]
        participants.append(identity)
        components.append(
            {"id": identity, "title": station["name"], "kind": "antenna", "roles": ["carrier", "instrument"]}
        )
        bindings.append(
            {"component_id": identity, "input_ref": physical.name, "object_id": "station:" + identity}
        )
    system = compose_experiment(
        "integration-study",
        system_id="network",
        epoch_utc=physical.scenario.epoch_utc,
        horizon_s=physical.scenario.horizon_s,
        components=components,
        model_bindings=bindings,
        observations=[
            {
                "id": "scan",
                "target_id": "target",
                "instrument_ids": participants,
                "window_s": [60.0, 100.0],
                "duration_s": 25.0,
            }
        ],
    )
    project = MissionProject(name="system-design-example")
    project.add_item(physical)
    project.add_item(system)
    return MissionPlanner(project, run_directory=Path(directory)), system


def variables():
    """Длительность меняет программу, время успокоения — физический вход."""
    return [
        {
            "name": "integration_s",
            "bounds": [20.0, 30.0],
            "step": 5.0,
            "targets": [{"path": ["observations", 0, "duration_s"]}],
        },
        {
            "name": "settle_s",
            "bounds": [2.0, 4.0],
            "step": 0.5,
            "targets": [
                {"input_ref": "network-input", "path": ["scenario", "config", "stations", 0, "settle_s"]}
            ],
        },
    ]


def run(directory):
    """Найти малую выборку вариантов, восстановить один и повторить его расчёт."""
    planner, system = make_experiment(directory)
    result = planner.run_task(
        system,
        task="optimize_experiment_system",
        variables=variables(),
        parameters={"generations": 1, "population": 4},
        repair_limit=0,
    )
    saved = design_candidate(planner, result)
    selected = planner.run_task(result, task="select_experiment_design", index=0)
    repeated = planner.run_task(selected, task="evaluate_experiment_system", repair_limit=0)
    assert repeated.feasible and repeated.objectives == saved["evaluation"]["objectives"]
    return {
        "evaluations": result.results["evaluation_count"],
        "front_size": len(result.results["front"]),
        "selected_parameters": saved["values"],
        "objectives": repeated.objectives,
        "objective_units": repeated.objective_units,
        "science_enabled": repeated.science is not None,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, required=True)
    print(json.dumps(run(parser.parse_args().directory), ensure_ascii=False, indent=2))
