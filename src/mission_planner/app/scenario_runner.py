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
        definition=None, compute_budget=None, plugins=None):
    """Run a user-authored graph; scenario is a label, never a Python executor ID."""
    from mission_planner.app.manipulator import MissionPlanner
    from mission_planner.app.pipelines import validate_pipeline
    from mission_planner.domain import EngineProfile, MissionProject, PipelineDefinition

    if definition is not None and (operation is not None or attributes):
        raise PlannerError('PIPELINE_INVALID', 'Параметры сохраняемого графа задаются в его шагах')
    source = source.clone()
    identity = source.to_dict()
    identity.pop('name', None)
    source.name = 'input-' + digest(identity)[:20]
    definition = definition.clone() if definition is not None else PipelineDefinition(
        name='workflow', profile=EngineProfile(name='explicit-inputs'),
        steps={'result': {'operation': operation or 'evaluate', 'obj': '@input',
                          'attributes': deepcopy(attributes or {})}})
    definition.name = 'pipeline-' + digest(definition.to_dict())[:20]
    # Admission happens against an in-memory project, before any directory/job exists.
    project = MissionProject(name=project_id)
    project.add_item(source)
    planner = MissionPlanner(project, plugins=plugins)
    bindings = {'input': source.name}
    descriptors = validate_pipeline(planner, definition, bindings=bindings, execution_kind='trainer')
    route = ('run_training_pipeline' if any(item.execution_kind == 'trainer' for item in descriptors.values())
             else 'run_pipeline')
    project.add_item(definition)
    request = {'bindings': bindings}
    if compute_budget is not None:
        request['compute_budget'] = compute_budget
    planner.validate_request(route, definition, request)
    store = ProjectStore(data_root)
    if not store.project_path(project_id).exists():
        store.create(project_id)
    def insert(target):
        for item in (source, definition):
            if item.name not in {value.name for value in target.get_items()}:
                target.add_item(item)
    store.mutate(project_id, insert)
    result, job = execute_operation(store, project_id, route, definition.name, request)
    materialized = MissionPlanner(store.open(project_id), artifact_store=store, plugins=plugins).materialize(result)
    receipt = {'scenario': scenario, 'input_name': source.name, 'pipeline_name': definition.name,
               'jobs': [job], 'result_name': result.name, 'status': materialized.data['status'],
               'results': materialized.data['steps'], 'project_path': str(store.project_path(project_id))}
    path = store.project_path(project_id) / 'runs' / ('pipeline-' + uuid.uuid4().hex + '.json')
    receipt['receipt_path'] = str(path)
    atomic_json(path, receipt)
    return receipt


def main(scenario, *, argv=None, plugins=None):
    """All domains use the same input, saved graph and operation parameters."""
    from mission_planner.domain import DOMAIN_TYPES, PipelineDefinition

    parser = argparse.ArgumentParser(prog=f'mission-planner scenario {scenario}',
                                     description='Вход и сохраняемый граф MSB → очередь → результаты')
    parser.add_argument('--data-root', type=Path, default=Path(os.environ.get('MISSION_PLANNER_DATA', 'data')))
    parser.add_argument('--project', default=scenario + '-example')
    parser.add_argument('--intent', type=Path, required=True, help='Явный JSON публичной MSB сущности из вашего опыта')
    parser.add_argument('--pipeline', type=Path, help='JSON PipelineDefinition с любыми установленными операциями')
    parser.add_argument('--operation', help='Одна операция MSB; по умолчанию evaluate')
    parser.add_argument('--attributes', type=Path, help='JSON параметров одной операции')
    parser.add_argument('--compute-budget', type=Path, help='JSON бюджета всего графа')
    parser.add_argument('--soap-root', type=Path, help='Каталог установленного SoapAdapter runtime')
    args = parser.parse_args(argv)
    os.environ['MISSION_PLANNER_DATA'] = str(args.data_root.resolve())
    if args.soap_root:
        os.environ['MISSION_PLANNER_SOAP_ROOT'] = str(args.soap_root.resolve())
    raw = json.loads(args.intent.read_text())
    kind = next((kind for kind in DOMAIN_TYPES if kind.__name__ == raw.get('type')), None)
    if kind is None:
        raise PlannerError('PIPELINE_INPUT', 'Неизвестный публичный тип MSB')
    source = kind.from_dict(raw)
    receipt = run(scenario, data_root=args.data_root, project_id=args.project, source=source,
        operation=args.operation, attributes=json.loads(args.attributes.read_text()) if args.attributes else None,
        definition=PipelineDefinition.from_dict(json.loads(args.pipeline.read_text())) if args.pipeline else None,
        compute_budget=json.loads(args.compute_budget.read_text()) if args.compute_budget else None, plugins=plugins)
    print(json.dumps(receipt, ensure_ascii=False, indent=2))
    if receipt['status'] != 'COMPLETE':
        raise SystemExit(2)
