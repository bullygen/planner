"""Один job на отдельный процесс: snapshot, MSB, manifest, журнал и commit результатов."""

import argparse
import json
import os
import traceback
from contextlib import ExitStack

from aps_app.jobs.job_manager import JobManager, job_subject, utc_now
from planner import MissionPlanner
from planner.runtime.provenance import software_manifest
from planner.domain import MissionProject, RunManifest
from planner.errors import PlannerError
from planner.storage.local_project_store import ProjectStore, atomic_json, digest, file_digest


class JobInterrupted(BaseException):
    """Не является domain error; прерывает nested MSB pipeline до следующей операции."""

    def __init__(self, state):
        self.state = state


class ControlInterceptor:
    """Cooperative boundary перед каждым MSB handler, включая nested operations."""

    def __init__(self, callback):
        self.callback = callback

    def __call__(self, request, call_next):
        self.callback()
        return call_next(request)


def execute_job(data_root, job_id, token):
    """Детерминированный вход из snapshot; пользовательские правки не меняют running job."""
    store = ProjectStore(data_root)
    jobs = JobManager(store)
    job = jobs.get(job_id)
    if job["token"] != token or job["status"] != "RUNNING":
        raise PlannerError("JOB_CLAIM_LOST", "Некорректный worker claim")
    directory = store.project_path(job["project_id"]) / "runs" / job_id
    try:
        with ExitStack() as cleanup:
            return _execute_job(store, jobs, job, directory, cleanup)
    except JobInterrupted as error:
        jobs.update(job_id, token, status=error.state)
    except Exception as error:  # noqa: BLE001 - persist admission/startup failures before a numerical manifest exists
        current = jobs.get(job_id)
        if current['token'] != token or current['status'] != 'RUNNING':
            raise
        atomic_json(directory / 'error.json', {'code': getattr(error, 'code', None),
            'error': str(error), 'traceback': traceback.format_exc()})
        jobs.update(job_id, token, status='FAILED', error=str(error))


def _execute_job(store, jobs, job, directory, cleanup):
    job_id, token = job['id'], job['token']
    request = jobs.read_request(job)
    from aps_app.jobs.job_publication import (
        ExternalEffectBoundary,
        reconcile_completion,
        request_identity,
        require_retry_safe,
    )
    if reconcile_completion(store, jobs, job, request=request):
        return
    require_retry_safe(directory)
    jobs.queue.check_claim(job_id, token, generation=job.get('fencing_token'))
    from aps_app.jobs.execution_receipt import write_environment
    write_environment(directory)
    from aps_app.jobs.compute_budget import RuntimeBudget, resolve_limits
    from planner.ports.runtime_budget import install_budget
    kind = job['execution_kind']
    budget = RuntimeBudget(directory, resolve_limits(job["attributes"].get("compute_budget"),
                            data_root=store.root, kind=kind, snapshot=True))
    install_budget(budget)
    cleanup.callback(install_budget, None)
    project = MissionProject.from_dict(json.loads((directory / "input-project.json").read_text()))
    subject = job_subject(project, job['object_name'])
    initial_names = {item.name for item in project.get_items()}

    def control():
        """Callback не блокирует GUI; используется в generational/ensemble boundaries."""
        budget.check()
        current = jobs.queue.check_claim(job_id, token, generation=job.get('fencing_token'))
        if current["requested"]:
            raise JobInterrupted("PAUSED" if current["requested"] == "pause" else "CANCELLED")

    def progress(value):
        """Durable progress переживает перезапуск web процесса."""
        jobs.update(job_id, token, progress=value)

    planner = MissionPlanner(project, artifact_store=store, run_directory=directory, job_reader=jobs.get,
                             journal_path=directory / "journal.json", control=control, progress=progress)
    cleanup.callback(planner.close)
    planner.add_interceptor(ControlInterceptor(control))
    planner.add_interceptor(ExternalEffectBoundary(planner.operation_catalogue, directory))
    from planner.ports.run_control import RunControl
    planner.registry.bind_run_control(RunControl(check=control, progress=progress,
        cancelled=lambda: bool(jobs.get(job_id)["requested"])))
    versions = software_manifest(planner=planner)
    from aps_app.jobs.environment import environment_digest, executor_manifest
    executor = executor_manifest() if request.get('provenance', {}).get('executor') is not None else None
    manifest_path = directory / "manifest.json"
    previous = json.loads(manifest_path.read_text()) if manifest_path.exists() else None
    if (previous and previous["versions"] != versions or
            request.get('engine_digest') is not None and request['engine_digest'] != environment_digest(versions, executor)):
        message = "Версии изменились; нужен новый run вместо resume"
        if previous:
            previous.update(state="FAILED", finished_at=utc_now())
            atomic_json(manifest_path, previous)
        atomic_json(directory / "error.json", {"code": "VERSION_MISMATCH", "error": message,
                                                "current_versions": versions})
        jobs.update(job_id, token, status="FAILED", error=message)
        return
    manifest = RunManifest(name=job_id, project_fingerprint=job["fingerprint"],
                           scenario_hash=digest(subject.to_dict()),
                           provenance={'execution_kind': kind, 'job_request': request_identity(request),
                                       'fencing_token': job.get('fencing_token', 0),
                                       'executor': executor},
                           started_at=previous["started_at"] if previous else utc_now(), versions=versions,
                           pipeline={"operation": job["operation"], "obj": job["object_name"], **job["attributes"]})
    atomic_json(directory / "pipeline.json", manifest.pipeline)
    jobs.update(job_id, token, pid=os.getpid())

    atomic_json(directory / "engine-lock.json", planner.registry.describe())
    manifest.state = "EVALUATING"
    atomic_json(manifest_path, manifest.to_dict())
    try:
        if project.fingerprint() != job['fingerprint'] or any(request.get(key) != expected for key, expected in {
                'operation': job['operation'], 'object_name': job['object_name'], 'attributes': job['attributes'],
                'project_fingerprint': job['fingerprint'], 'execution_kind': kind}.items()):
            raise PlannerError('JOB_INPUT_CHANGED', 'Закреплённые входы задания изменились')
        descriptor = planner.operation_catalogue.resolve(job['operation'], job['attributes'])
        fixed = request.get('operation_contract')
        if fixed is not None and fixed != {'id': descriptor.id, 'schema_id': descriptor.schema_id,
                'contract_version': descriptor.contract_version, 'provider_id': descriptor.provider_id,
                'provider_version': descriptor.provider_version, 'descriptor_sha256': digest(descriptor.describe())}:
            raise PlannerError('OPERATION_VERSION_UNSUPPORTED', 'Контракт провайдера изменился после enqueue')
        normalized = planner.validate_request(job['operation'], subject, job['attributes'],
                                             contract_version=fixed['contract_version'] if fixed else None)
        attributes = {key: value for key, value in normalized.items() if key != "compute_budget"}
        result = getattr(planner, job["operation"])(subject, **attributes)
        control()
        manifest.provenance = {**manifest.provenance, 'result_name': getattr(result, 'name', None)}
        atomic_json(directory / "output-project.json", project.to_dict())
        from planner.runtime.evaluation_measurements import publish_measurements
        publish_measurements(store, job['project_id'], directory, manifest, result)
        # В рабочую версию добавляются только новые immutable результаты. Исходная
        # конфигурация running snapshot не перезаписывает правки пользователя.
        def merge(current):
            """Single-writer commit результатов; collision с иным содержимым запрещён."""
            names = {item.name for item in current.get_items()}
            for item in project.get_items():
                if item.name in initial_names:
                    continue
                if item.name in names:
                    if current.get_item(item.name).to_dict() != item.to_dict():
                        raise PlannerError("RESULT_COLLISION", "Имя результата занято другим содержимым")
                else:
                    current.add_item(item)
            from planner.domain.publications import merge_publications
            merge_publications(current, project)
            current.add_item(manifest)
            from planner.domain.publications import record_publication
            record_publication(current, manifest)
        manifest.state, manifest.finished_at = "COMPLETE", utc_now()
        from aps_app.jobs.run_artifacts import publish_run_evidence
        publish_run_evidence(store, job['project_id'], directory, manifest,
                             [item for item in project.get_items() if item.name not in initial_names], result=result)
        # Keep the same lock order as enqueue: project first, queue row second.
        # No newer attempt can be assigned while the immutable project commit
        # is published; a stale generation cannot enter this boundary.
        with store.lock(job['project_id']), jobs.publication_guard(job_id, token, generation=job.get('fencing_token')):
            store.mutate(job["project_id"], merge)
        atomic_json(manifest_path, manifest.to_dict())
        jobs.update(job_id, token, status="COMPLETE", result_name=getattr(result, "name", None))
    except JobInterrupted as error:
        manifest.state = error.state
        jobs.update(job_id, token, status=error.state)
    except Exception as error:  # noqa: BLE001 - persist arbitrary installed-provider failures at the worker boundary
        if jobs.get(job_id)['token'] != token:
            raise
        if reconcile_completion(store, jobs, job, request=request):
            # Publication committed before the queue/filesystem acknowledgement failed.
            manifest = store.open(job['project_id']).get_item(job_id)
            return
        manifest.state, manifest.finished_at = "FAILED", utc_now()
        atomic_json(directory / "error.json", {"code": getattr(error, 'code', None),
                                                "error": str(error), "traceback": traceback.format_exc()})
        jobs.update(job_id, token, status="FAILED", error=str(error))
    finally:
        journal = directory / "journal.json"
        if manifest.state != 'COMPLETE' and journal.exists():
            manifest.journal_sha256 = file_digest(journal)
        try:
            with jobs.publication_guard(job_id, token, generation=job.get('fencing_token'),
                                        allow_expired=True, allow_terminal=True):
                atomic_json(manifest_path, manifest.to_dict())
                atomic_json(directory / "metrics.json", planner.metrics.snapshot())
        except PlannerError as error:
            if error.code != 'JOB_CLAIM_LOST':
                raise


def main():
    """Entrypoint вызывается worker supervisor с серверным data root и claim token."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-root", required=True)
    parser.add_argument("--job", required=True)
    parser.add_argument("--token", required=True)
    arguments = parser.parse_args()
    execute_job(arguments.data_root, arguments.job, arguments.token)


if __name__ == "__main__":
    main()
