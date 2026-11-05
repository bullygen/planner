"""Shared typed-workflow runner using the same MSB/worker and projects as the web UI."""

import argparse
from copy import deepcopy
import json
import os
import time
import uuid
from pathlib import Path

from mission_planner.app.job_manager import JobManager
from mission_planner.app.worker import run_worker
from mission_planner.app.registry import EngineRegistry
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


def run(scenario, *, data_root, project_id, source, operation=None, attributes=None,
        workflow_configuration=None, plugins=None):
    """Save a validated typed input, execute its declared steps, and retain receipts."""
    workflow = EngineRegistry(plugins=plugins).scenario_workflow(scenario)
    if not isinstance(source, workflow.input_type):
        raise PlannerError('SCENARIO_INPUT', 'Тип входа не совпадает с объявленным маршрутом',
                           expected=workflow.input_type.__name__)
    if attributes is not None and not isinstance(attributes, dict):
        raise PlannerError('SCENARIO_INPUT', 'Параметры операции должны быть JSON объектом')
    source = source.clone()
    steps = workflow.prepare(scenario, source, operation, deepcopy(attributes or {}), deepcopy(workflow_configuration))
    if (not isinstance(steps, (tuple, list)) or not steps or any(
            not isinstance(step, (tuple, list)) or len(step) != 2 or
            not isinstance(step[0], str) or not step[0].strip() or not isinstance(step[1], dict) for step in steps)):
        raise PlannerError('SCENARIO_WORKFLOW_INVALID', 'Нужна непустая последовательность операций с JSON параметрами')
    try:
        for _ in json.JSONEncoder(allow_nan=False).iterencode(steps):
            pass
    except (TypeError, ValueError, OverflowError) as error:
        raise PlannerError('SCENARIO_WORKFLOW_INVALID', 'Параметры шагов должны быть конечными JSON данными') from error
    steps = deepcopy(steps)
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
    result = source
    for step, parameters in steps:
        result, job = execute_operation(store, project_id, step, result.name, deepcopy(parameters))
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


def main(scenario, *, argv=None, plugins=None):
    """The installed workflow owns JSON loading, example inputs and optional CLI hooks."""
    registry = EngineRegistry(plugins=plugins)
    workflow = registry.scenario_workflow(scenario)
    parser = argparse.ArgumentParser(prog=f"mission-planner scenario {scenario}",
                                     description=f"Сценарий {scenario}: MSB → очередь → результаты проекта")
    parser.add_argument("--data-root", type=Path, default=Path(os.environ.get("MISSION_PLANNER_DATA", "data")))
    parser.add_argument("--project", default=scenario + "-example")
    parser.add_argument("--intent", type=Path, help="JSON входа объявленного сценарного маршрута")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--options", default="{}", help="JSON параметров встроенного synthetic примера")
    parser.add_argument("--operation", help="Явная операция MSB; по умолчанию используются шаги маршрута")
    parser.add_argument("--attributes", type=Path, help="JSON параметров операции и compute_budget")
    parser.add_argument("--workflow-config", type=Path, help="JSON конфигурации сценарного маршрута")
    if workflow.configure_parser is not None:
        workflow.configure_parser(parser)
    args = parser.parse_args(argv)
    os.environ["MISSION_PLANNER_DATA"] = str(args.data_root.resolve())
    if workflow.prepare_environment is not None:
        workflow.prepare_environment(args)
    source = (workflow.input_type.from_dict(json.loads(args.intent.read_text())) if args.intent else
              registry.make_example(scenario, seed=args.seed, options=json.loads(args.options)))
    configuration = json.loads(args.workflow_config.read_text()) if args.workflow_config else None
    if workflow.default_configuration is not None and args.intent is None and configuration is None and args.operation is None:
        configuration = workflow.default_configuration(seed=args.seed)
    receipt = run(scenario, data_root=args.data_root, project_id=args.project, source=source,
                  operation=args.operation, attributes=json.loads(args.attributes.read_text()) if args.attributes else {},
                  workflow_configuration=configuration, plugins=plugins)
    print(json.dumps(receipt, ensure_ascii=False, indent=2))
    if receipt.get("feasible") is False:
        raise SystemExit(2)
