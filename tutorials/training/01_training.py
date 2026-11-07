"""CPU пример: MSB dataset → training; с заданным benchmark → регистрация.

Запуск: python tutorials/training/01_training.py --data-root /data/tutorial-training
Зависимости устанавливаются заранее по docs/deployment/DEPENDENCIES.md. Учебная сеть не
получает production status, размер набора не достаточен для научной приёмки.
"""

import argparse
import json

from mission_planner.app.manipulator import MissionPlanner
from mission_planner.plugins.training.graph_transformer.workflow.pipelines import (
    dataset_pipeline,
    training_pipeline,
)
from mission_planner.scenarios.training import demo_intent, smoke_training_configuration
from mission_planner.storage.local_project_store import ProjectStore


def main():
    """Повторный запуск сохраняет completed teacher/simulation/epoch checkpoints."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", required=True)
    parser.add_argument("--project", default="training-tutorial")
    parser.add_argument("--benchmark-config", help="JSON критериев сравнения: с ним выполняется полный train → benchmark → register")
    arguments = parser.parse_args()
    store = ProjectStore(arguments.data_root)
    project = store.open(arguments.project) if store.project_path(arguments.project).exists() else store.create(arguments.project)
    run = store.project_path(project.name) / "runs" / "tutorial-training"
    run.mkdir(parents=True, exist_ok=True)
    planner = MissionPlanner(project, artifact_store=store, run_directory=run, journal_path=run / "journal.json")
    source = demo_intent()
    if source.name not in {item.name for item in project.get_items()}:
        source = planner.configure(project, entity=source.to_dict())
    else:
        source = project.get_item(source.name)
    pipeline = {
        **dataset_pipeline(source.config, source=source.name),
        "training": {"operation": "train", "obj": "@dataset", "configuration": smoke_training_configuration()},
    }
    if arguments.benchmark_config:
        from pathlib import Path
        pipeline = training_pipeline(source.config, source=source.name, training=smoke_training_configuration(),
                                     benchmark=json.loads(Path(arguments.benchmark_config).read_text()))
    from mission_planner.storage.local_project_store import atomic_json
    # MSB pipeline принимает data: @references разрешаются библиотекой.
    atomic_json(run / "pipeline.json", pipeline)
    # Исполняется именно сохранённое определение, прочитанное обычным JSON parser.
    result = planner.pipeline(json.loads((run / "pipeline.json").read_text()), raise_on_error=False)
    store.save(project.name, project)
    if result.failed:
        print(json.dumps({"failed_steps": result.failed, "project_path": str(store.project_path(project.name))}, ensure_ascii=False))
        raise SystemExit(2)
    entry = result.output
    print(json.dumps({"result": entry.name, "type": type(entry).__name__, "state": entry.state,
                      "project_path": str(store.project_path(project.name))}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
