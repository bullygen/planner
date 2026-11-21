"""Execute one pinned MSB request with local files only; never connect to the queue.

The launcher owns process/container isolation and hard resource enforcement.
This entrypoint owns the existing planner invocation and a private ProjectStore.
"""

import argparse
import traceback
from contextlib import ExitStack
from pathlib import Path

from aps_app.jobs.bundle import input_references, materialize_inputs, read_json, verify_bundle
from aps_app.jobs.environment import environment_digest, executor_manifest
from aps_app.jobs.invocation import ControlInterceptor, JobInterrupted, invoke_request, job_subject, utc_now
from aps_app.jobs.job_publication import ExternalEffectBoundary, request_identity
from aps_app.jobs.run_artifacts import publish_run_evidence
from planner import MissionPlanner
from planner.domain import MissionProject, RunManifest
from planner.domain.jobs import artifact_references
from planner.errors import PlannerError
from planner.ports.run_control import RunControl
from planner.ports.runtime_budget import install_budget
from planner.runtime.compute_budget import RuntimeBudget, resolve_limits
from planner.runtime.evaluation_measurements import publish_measurements
from planner.runtime.provenance import software_manifest
from planner.storage.local_project_store import atomic_json, digest, file_digest

OUTPUT_FORMAT = 'aps-job-output-1.0'


def execute_bundle(input_root, work_root):
    """A fresh workspace per fencing generation; write the completion receipt last."""
    input_root, work_root = Path(input_root).resolve(), Path(work_root).resolve()
    if input_root.is_relative_to(work_root) or work_root.is_relative_to(input_root):
        raise PlannerError('JOB_WORKSPACE_INVALID', 'Входы и workspace должны быть отдельными каталогами')
    request, bundle, snapshot = verify_bundle(input_root)
    from aps_app.jobs.execution_receipt import require_executor
    from aps_app.jobs.isolation import executor_kind, job_scope
    require_executor(request, executor_kind())
    work_root.mkdir(parents=True, exist_ok=False)
    receipt = {'format_id': OUTPUT_FORMAT, **{key: bundle[key] for key in
        ('job_id', 'project_id', 'fencing_token', 'request_sha256')}, 'state': 'FAILED'}
    directory = work_root / 'run'
    directory.mkdir()
    atomic_json(directory / 'usage.json', {'wall_time_s': bundle['prior_usage']['wall_time_s']})
    atomic_json(directory / 'simulator-calls.json', {'count': bundle['prior_usage']['simulator_calls']})
    manifest = None
    try:
        with ExitStack() as cleanup:
            cleanup.enter_context(job_scope(request, work_root))
            # Discover installed providers before restoring their registered MSB types.
            from planner.runtime.extensions import installed_plugins
            plugins = installed_plugins()
            project = MissionProject.from_dict(snapshot)
            if project.name != request['project_id'] or project.fingerprint() != request['project_fingerprint']:
                raise PlannerError('JOB_INPUT_CHANGED', 'Снимок не соответствует запросу')
            store = materialize_inputs(work_root / 'data', input_root, request, project)
            initial_names = {item.name for item in project.get_items()}
            limits = resolve_limits(request['attributes'].get('compute_budget'), snapshot=True)
            budget = RuntimeBudget(directory, limits)
            install_budget(budget)
            cleanup.callback(install_budget, None)

            def control():
                budget.check()
                if (work_root / 'control.json').exists():
                    command = read_json(work_root, 'control.json', max_bytes=1024)
                    if command.get('action') in {'pause', 'cancel'}:
                        raise JobInterrupted('PAUSED' if command['action'] == 'pause' else 'CANCELLED')

            def progress(value):
                atomic_json(directory / 'progress.json', value)

            planner = MissionPlanner(project, plugins=plugins, artifact_store=store, run_directory=directory, model_inputs=request.get("provenance", {}).get("model_inputs"),
                journal_path=directory / 'journal.json', control=control, progress=progress)
            cleanup.callback(planner.close)
            planner.add_interceptor(ControlInterceptor(control))
            planner.add_interceptor(ExternalEffectBoundary(planner.operation_catalogue, directory, restricted=True))
            planner.registry.bind_run_control(RunControl(check=control, progress=progress,
                cancelled=lambda: (work_root / 'control.json').exists()))
            versions, executor = software_manifest(planner=planner), executor_manifest()
            if request['engine_digest'] != environment_digest(versions, executor):
                raise PlannerError('VERSION_MISMATCH', 'Установленный runtime не соответствует закреплённому окружению')
            fixed_environment = request.get('provenance', {}).get('environment')
            if fixed_environment:
                from aps_app.catalogue.manifest import verify_environment
                environment = read_json(store.project_path(project.name), fixed_environment['manifest_ref']['relative_path'])
                if (environment['digest'] != fixed_environment['manifest_digest']
                        or environment['catalog_digest'] != fixed_environment['catalog_digest']):
                    raise PlannerError('ENVIRONMENT_MANIFEST_CHANGED', 'Закреплённый каталог изменился')
                verify_environment(planner, environment)
            manifest = RunManifest(name=request['job_id'], project_fingerprint=request['project_fingerprint'],
                scenario_hash=digest(job_subject(project, request['object_name']).to_dict()),
                started_at=utc_now(), versions=versions, state='EVALUATING',
                pipeline={'operation': request['operation'], 'obj': request['object_name'], **request['attributes']},
                artifacts=input_references(request), provenance={
                    'execution_kind': request['execution_kind'], 'job_request': request_identity(request),
                    'fencing_token': bundle['fencing_token'], 'executor': executor,
                    **({'resource_allocation': bundle['resource_allocation']} if bundle.get('resource_allocation') else {}),
                    **{key: request['provenance'][key] for key in ('environment', 'experiment_revision')
                       if key in request.get('provenance', {})}})
            from aps_app.jobs.execution_receipt import write_environment
            write_environment(directory)
            atomic_json(directory / 'engine-lock.json', planner.registry.describe())
            atomic_json(directory / 'manifest.json', manifest.to_dict())
            try:
                control()
                result = invoke_request(planner, request)
                control()
                manifest.provenance = {**manifest.provenance, 'result_name': getattr(result, 'name', None)}
                publish_measurements(store, project.name, directory, manifest, result)
                publish_run_evidence(store, project.name, directory, manifest,
                    [item for item in project.get_items() if item.name not in initial_names], result=result)
                manifest.state, manifest.finished_at = 'COMPLETE', utc_now()
                store.save(project.name, project)
                atomic_json(directory / 'output-project.json', project.to_dict())
                atomic_json(directory / 'manifest.json', manifest.to_dict())
                # Verify all references, including inputs reused by outputs, before the receipt.
                references = artifact_references([project.to_dict(), manifest.to_dict()])
                for reference in references:
                    store.artifact_path(project.name, reference)
                receipt.update(state='COMPLETE', result_name=getattr(result, 'name', None),
                    project_sha256=file_digest(directory / 'output-project.json'),
                    manifest_sha256=file_digest(directory / 'manifest.json'),
                    artifacts=[ref.to_dict() for ref in references])
            finally:
                atomic_json(directory / 'metrics.json', planner.metrics.snapshot())
    except JobInterrupted as error:
        receipt['state'] = error.state
    except Exception as error:  # noqa: BLE001 - persist arbitrary provider failures at the executor boundary
        receipt['state'] = 'FAILED'
        receipt['error'] = {'code': getattr(error, 'code', None), 'message': str(error)}
        atomic_json(directory / 'error.json', {**receipt['error'], 'traceback': traceback.format_exc()})
    if receipt['state'] != 'COMPLETE' and manifest is not None:
        manifest.state, manifest.finished_at = receipt['state'], utc_now()
        if (directory / 'journal.json').is_file():
            manifest.journal_sha256 = file_digest(directory / 'journal.json')
        atomic_json(directory / 'manifest.json', manifest.to_dict())
    atomic_json(work_root / 'output.json', receipt)
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', required=True)
    parser.add_argument('--work', required=True)
    parser.add_argument('--launcher-identity')
    arguments = parser.parse_args()
    from contextlib import nullcontext

    from aps_app.jobs.isolation import container_scope
    with container_scope(arguments.input, arguments.launcher_identity) if arguments.launcher_identity else nullcontext():
        result = execute_bundle(arguments.input, arguments.work)
    raise SystemExit(0 if result['state'] == 'COMPLETE' else 1)


if __name__ == '__main__':
    main()
