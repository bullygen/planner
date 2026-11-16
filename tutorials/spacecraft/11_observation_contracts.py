"""Условия, веса и частичная экспозиция наблюдения КА без запуска моделей.

ObservationGoal задаёт длительность, окно, ресурсы и условия одного наблюдения.
Цель помещается в ExperimentIntent для работы через общий API MSB.
Создание этих входов само по себе не запускает оптимизацию L1.

Один учебный источник. SyntheticDataset задан вручную для иллюстрации
интерфейса L4; его экспозиция не является результатом SOAP или наблюдения.
"""

import json

from mission_planner.app.extensions import ApplicationPlugin
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import (
    EngineProfile,
    ExperimentIntent,
    Goals,
    MissionProject,
    ObservationGoal,
    ScenarioSnapshot,
    SyntheticDataset,
    TimeWindow,
)
from mission_planner.plugins.science.spacecraft.spacecraft import SingleDishScienceEngine
from mission_planner.plugins.science.spacecraft.spacecraft_observations import SpacecraftObservations


def main():
    """Показать сценарную проекцию общей цели и независимость научных компонент."""
    goal = ObservationGoal(
        name="observe-source",
        kind="point",
        target_id="source",
        duration_s=1200.0,
        priority=2.0,
        windows=[TimeWindow(name="window", start_s=0.0, end_s=2400.0)],
        resources=["receiver"],
        parameters={
            "scientific_value": 10.0,
            "urgency": 3.0,
            "partial_science_allowed": True,
            "predicates": {"env": ["allowed-start"]},
            "produces_observations": True,
        },
    )
    scene = ScenarioSnapshot(
        name="contract",
        scenario="spacecraft",
        epoch_utc="2026-01-01T00:00:00Z",
        horizon_s=2400.0,
        time_quantum_s=60.0,
        profile=EngineProfile(name="unused"),
        config={
            "sources": [{"source_id": "source", "ra_rad": 0.0, "dec_rad": 0.0, "frame": "ICRF"}],
            "constraints": [
                {
                    "name": "allowed-start",
                    "kind": "hard",
                    "expression": {"kind": "formula", "goal_ids": [goal.name], "source": "start >= 0"},
                }
            ],
        },
    )
    goals = Goals(name="goals")
    goals.add(goal)
    intent = ExperimentIntent(name="request", scenario=scene, goals=goals)
    project = MissionProject(name="contracts")
    project.add_item(intent)
    # Сценарный шаг использует одну общую операцию run_task и не требует движков.
    planner = MissionPlanner(
        project, plugins=(ApplicationPlugin(name="view", tasks=(SpacecraftObservations,)),)
    )
    report = planner.run_task(intent, task="spacecraft_observations", limit=1)
    assert report["observations"][0]["obs_type"]["status"] == "PENDING"
    print(json.dumps(report, ensure_ascii=False))

    # Ни один L3 не вызывается: это явно сконструированная таблица интерфейса.
    data = SyntheticDataset(
        name="synthetic-contract",
        scenario=scene,
        schedule_hash="synthetic-example",
        fidelity="proxy",
        arrays={
            "goals": [
                {
                    "goal_id": goal.name,
                    "mode": goal.kind,
                    "priority": goal.priority,
                    "scientific_value": 10.0,
                    "urgency": 3.0,
                    "scheduled": True,
                    "optional": False,
                    "high_priority": False,
                }
            ]
        },
        records=[{"goal_id": goal.name, "science_completion": 0.5, "exposure_s": 600.0}],
        provenance={"synthetic": True, "purpose": "L4 interface example; no physical execution"},
    )
    evaluated = SingleDishScienceEngine().infer(data)
    assert evaluated.metrics["scientific_value"] == 5.0
    assert evaluated.metrics["completed_priority"] == 1.0
    assert evaluated.metrics["completed_urgency"] == 1.5
    print(json.dumps(evaluated.metrics, ensure_ascii=False))


if __name__ == "__main__":
    main()
