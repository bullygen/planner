"""Общий CLI для четырёх сценарных пакетов, использующий тот же MSB/worker, что web."""

import argparse
import json
import time
import uuid
from pathlib import Path

from mission_planner.app.job_manager import JobManager
from mission_planner.app.worker import run_worker
from mission_planner.domain import ExperimentIntent, ScenarioGeneratorConfig
from mission_planner.errors import PlannerError
from mission_planner.storage.local_project_store import ProjectStore, atomic_json, digest


def execute_operation(store, project_id, operation, object_name, attributes):
    """Локальный worker забирает только созданный здесь job, не чужую очередь."""
    jobs = JobManager(store)
    project = store.open(project_id)
    job = jobs.enqueue(project_id, operation, object_name, attributes, "scenario-python", project.fingerprint())
    kind = job['execution_kind']
    while (state := jobs.get(job["id"]))["status"] in ("QUEUED", "RUNNING"):
        if state["status"] == "QUEUED":
            run_worker(store.root, kind=kind, once=True, job_id=job["id"])
        else:
            time.sleep(.2)
    state = jobs.get(job["id"])
    if state["status"] != "COMPLETE":
        raise PlannerError("SCENARIO_RUN_FAILED", state.get("error") or state["status"], job_id=job["id"])
    return store.open(project_id).get_item(state["result_name"]), job["id"]


def run(scenario, *, data_root, project_id, source, operation=None, attributes=None, training_configuration=None):
    """Сохранить вход и результаты; готовый проект открывается браузером без конвертации."""
    if scenario == "training":
        if not isinstance(source, ScenarioGeneratorConfig):
            raise PlannerError("SCENARIO_INPUT", "Обучению нужен ScenarioGeneratorConfig")
    elif not isinstance(source, ExperimentIntent) or source.scenario.scenario != scenario:
        raise PlannerError("SCENARIO_INPUT", "Тип/сценарий входного намерения не совпадает с выбранным workflow")
    source = source.clone()
    identity = source.to_dict()
    identity.pop("name", None)
    source.name = scenario + "-" + digest(identity)[:16]
    store = ProjectStore(data_root)
    if not store.project_path(project_id).exists():
        store.create(project_id)
    def insert(project):
        """Новый вход не изменяет уже рассчитанную версию с другим hash."""
        if source.name not in {item.name for item in project.get_items()}:
            project.add_item(source)
    store.mutate(project_id, insert)
    receipt = {"scenario": scenario, "input_name": source.name, "jobs": [], "results": [],
               "project_path": str(store.project_path(project_id))}
    receipt_path = store.project_path(project_id) / "runs" / ("scenario-" + uuid.uuid4().hex + ".json")
    atomic_json(receipt_path, receipt)
    attributes = dict(attributes or {})
    if scenario == "training" and operation is None:
        if training_configuration is None:
            raise PlannerError("TRAINING_CONFIGURATION_REQUIRED", "Задайте явную конфигурацию обучения")
        steps = [("dataset", attributes), ("train", {"configuration": training_configuration,
                  **({"compute_budget": attributes["compute_budget"]} if "compute_budget" in attributes else {})})]
    else:
        steps = [(operation or "evaluate", attributes)]
    result = source
    for step, parameters in steps:
        result, job = execute_operation(store, project_id, step, result.name, parameters)
        receipt["jobs"].append(job)
        receipt["results"].append({"operation": step, "name": result.name, "type": type(result).__name__})
        atomic_json(receipt_path, receipt)
    receipt["result_name"] = result.name
    if hasattr(result, "feasible"):
        receipt.update(feasible=result.feasible, objectives=result.objectives,
                       violations=[v.to_dict() for v in result.schedule.violations])
    if hasattr(result, "state"):
        receipt["state"] = result.state
    receipt["receipt_path"] = str(receipt_path)
    atomic_json(receipt_path, receipt)
    return receipt


def main(scenario, *, demo, configure_parser=None, prepare_environment=None, default_training=None):
    """Встроенные данные всегда sandbox; импортированный JSON проходит обычные проверки."""
    parser = argparse.ArgumentParser(description=f"Сценарий {scenario}: MSB → очередь → результаты проекта")
    parser.add_argument("--data-root", type=Path, default=Path("data"))
    parser.add_argument("--project", default=scenario + "-example")
    parser.add_argument("--intent", type=Path, help="ExperimentIntent или ScenarioGeneratorConfig JSON")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--options", default="{}", help="JSON параметров встроенного synthetic примера")
    parser.add_argument("--operation", help="Явная операция MSB; по умолчанию evaluate или dataset/train (benchmark задаётся отдельно)")
    parser.add_argument("--attributes", type=Path, help="JSON параметров операции и compute_budget")
    parser.add_argument("--training-config", type=Path, help="JSON архитектуры, стадий и гиперпараметров")
    if configure_parser is not None:
        configure_parser(parser)
    args = parser.parse_args()
    if prepare_environment is not None:
        prepare_environment(args)
    cls = ScenarioGeneratorConfig if scenario == "training" else ExperimentIntent
    source = cls.from_dict(json.loads(args.intent.read_text())) if args.intent else demo(scenario, seed=args.seed, **json.loads(args.options))
    configuration = json.loads(args.training_config.read_text()) if args.training_config else None
    if default_training is not None and args.intent is None and configuration is None:
        configuration = default_training(seed=args.seed)
    receipt = run(scenario, data_root=args.data_root, project_id=args.project, source=source,
                  operation=args.operation, attributes=json.loads(args.attributes.read_text()) if args.attributes else {},
                  training_configuration=configuration)
    print(json.dumps(receipt, ensure_ascii=False, indent=2))
    if receipt.get("feasible") is False:
        raise SystemExit(2)
