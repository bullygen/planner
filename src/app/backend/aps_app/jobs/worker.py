"""Worker supervisor: процесс на job, отдельные CPU/trainer очереди и crash recovery."""

import json
import os
import signal
import subprocess
import sys
import time
import uuid
from datetime import UTC
from pathlib import Path

import planner

from aps_app.jobs.compute_budget import ProcessMonitor, resolve_limits
from aps_app.jobs.job_manager import JobManager
from planner.errors import PlannerError
from planner.storage.local_project_store import ProjectStore, atomic_json


def recover_orphans(jobs):
    """Не перехватывать живой claim другого worker; умерший job оставить PAUSED для resume."""
    recovered = []
    for job in jobs.list():
        if job["status"] != "RUNNING":
            continue
        alive = False
        if job["pid"]:
            try:
                command = (Path("/proc") / str(job["pid"]) / "cmdline").read_bytes().split(b"\0")
                alive = job["id"].encode() in command and job["token"].encode() in command
            except OSError:
                pass
        # Между claim и Popen есть короткое окно. Свежий claim не считаем orphan.
        from datetime import datetime
        age = (datetime.now(UTC) - datetime.fromisoformat(job["updated_at"])).total_seconds()
        if not alive and age > 60:
            directory = jobs.store.project_path(job["project_id"]) / "runs" / job["id"]
            claim = directory / "process-claim.json"
            if claim.exists():
                marker = json.loads(claim.read_text())["marker"]
                # Остановка по сохранённому marker не зависит от новой политики.
                ProcessMonitor(None, marker, directory, {}).terminate()
            from aps_app.jobs.job_publication import reconcile_completion
            try:
                completed = reconcile_completion(jobs.store, jobs, job)
            except PlannerError as error:
                jobs.update(job['id'], job['token'], status='FAILED', error=str(error))
                atomic_json(directory / 'error.json', {'code': error.code, 'error': str(error)})
                recovered.append(job['id'])
                continue
            if completed:
                recovered.append(job['id'])
                continue
            jobs.queue.recover_stopped(job['id'], job['token'], job.get('fencing_token', 0),
                                       executor_stopped=True,
                                       external_outcome_unknown=(directory / 'external-effect.json').exists())
            recovered.append(job["id"])
    return recovered


def supervise_job(store, jobs, current):
    """Принудительный предел снаружи native/GDS/PyTorch и сохранение usage при resume."""
    directory = store.project_path(current["project_id"]) / "runs" / current["id"]
    request = jobs.read_request(current)
    from aps_app.jobs.job_publication import reconcile_completion, require_retry_safe
    if reconcile_completion(store, jobs, current, request=request):
        return
    require_retry_safe(directory)
    kind = current['execution_kind']
    limits = resolve_limits(current["attributes"].get("compute_budget"), data_root=store.root, kind=kind, snapshot=True)
    from aps_app.jobs.execution_receipt import process_requirements, publish_receipt
    requirements = process_requirements(directory, limits)
    marker = uuid.uuid4().hex
    atomic_json(directory / "process-claim.json", {"marker": marker, "limits": limits})
    forced = None
    with (directory / "worker.log").open("ab") as log:
        environment = dict(os.environ, MISSION_PLANNER_DATA=str(store.root), MISSION_PLANNER_JOB_MARKER=marker,
                           MISSION_PLANNER_EXPECTED_PACKAGE_ROOT=str(Path(__file__).resolve().parents[1]),
                           APS_EXPECTED_PLANNER_ROOT=str(Path(planner.__file__).resolve().parent),
                           MISSION_PLANNER_PROCESS_CPUS=str(int(limits["cpu_count"])),
                           MPLCONFIGDIR=str(store.root / "system" / "matplotlib"))
        environment.update({key: str(requirements.get('blas_threads', int(limits["cpu_count"]))) for key in
            ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS", "CMAKE_BUILD_PARALLEL_LEVEL")})
        if requirements.get('gpu_count') == 0:
            environment['CUDA_VISIBLE_DEVICES'] = ''
        process = subprocess.Popen([sys.executable, "-m", "aps_app.jobs.job_entrypoint",
            "--data-root", str(store.root), "--job", current["id"], "--token", current["token"]],
            stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True,
            env=environment)
        monitor = ProcessMonitor(process, marker, directory, limits)
        jobs.update(current["id"], current["token"], pid=process.pid)
        heartbeat, save_usage, requested_at = time.monotonic(), 0., None
        try:
            while process.poll() is None:
                usage = monitor.sample()
                budget_error = monitor.exceeded(usage)
                state = jobs.get(current["id"])
                if state["requested"] and requested_at is None:
                    requested_at = time.monotonic()
                if budget_error:
                    forced = ("FAILED", "COMPUTE_BUDGET_EXHAUSTED: " + budget_error)
                elif requested_at is not None and time.monotonic() - requested_at >= limits["cancel_grace_s"]:
                    forced = ("PAUSED" if state["requested"] == "pause" else "CANCELLED",
                              "Принудительная остановка после периода сохранения checkpoint")
                if forced:
                    monitor.terminate()
                    break
                now = time.monotonic()
                if now - heartbeat >= 10:
                    jobs.update(current["id"], current["token"], pid=process.pid)
                    heartbeat = now
                if now - save_usage >= 1:
                    atomic_json(directory / "usage.json", usage)
                    save_usage = now
                time.sleep(.2)
        finally:
            usage = monitor.sample()
            monitor.terminate()  # включая native setsid после завершения Python parent
            process.wait()
            usage = usage | {"exit_code": process.returncode, "forced_stop": forced[1] if forced else None}
            atomic_json(directory / "usage.json", usage)
        final = jobs.get(current["id"])
        completed = reconcile_completion(store, jobs, final, request=request) if final['status'] != 'COMPLETE' else True
        if not completed and (forced or final["status"] == "RUNNING"):
            status, error = forced or ("PAUSED", f"Процесс прерван (exit={process.returncode}); доступен resume")
            jobs.update(current["id"], current["token"], status=status, error=error)
            manifest_path = directory / "manifest.json"
            if manifest_path.exists():
                from aps_app.jobs.job_manager import utc_now
                manifest = json.loads(manifest_path.read_text())
                manifest.update(state=status, finished_at=utc_now())
                manifest["provenance"] = dict(manifest.get("provenance", {}), supervisor_stop=error)
                atomic_json(manifest_path, manifest)
        publish_receipt(store, current, jobs.get(current['id']), directory, usage, requirements=requirements)


def run_worker(data_root, *, kind="worker", once=False, job_id=None):
    """Worker не делает fork живого MSB graph; child заново открывает immutable snapshot."""
    store, stopping = ProjectStore(data_root), False
    jobs = JobManager(store)
    current = None

    def stop(_signal, _frame):
        """SIGTERM останавливает принятие jobs и просит current job сохранить checkpoint."""
        nonlocal stopping
        stopping = True
        if current is not None:
            job = jobs.get(current["id"])
            if job["status"] == "RUNNING" and not job["requested"]:
                jobs.request(current["id"], "pause")

    previous_handlers = {sig: signal.signal(sig, stop) for sig in (signal.SIGTERM, signal.SIGINT)}
    try:
        recover_orphans(jobs)
        recovered_at = time.monotonic()
        while not stopping:
            if time.monotonic() - recovered_at >= 30:
                recover_orphans(jobs)
                recovered_at = time.monotonic()
            current = jobs.claim(kind=kind, job_id=job_id)
            if current is None:
                if once or job_id is not None:
                    return
                time.sleep(.5)
                continue
            try:
                supervise_job(store, jobs, current)
            except Exception as error:  # noqa: BLE001 - keep the supervisor alive after arbitrary child/provider failures
                # Сервер мог измениться после enqueue/resume. Недоступная
                # ёмкость до Popen не должна лишать snapshot возможности resume.
                waiting_for_resources = isinstance(error, PlannerError) and error.code in {
                    "RESOURCE_CAPACITY_EXCEEDED", "RESOURCE_CAPS_INVALID"}
                jobs.update(current["id"], current["token"],
                            status="PAUSED" if waiting_for_resources else "FAILED", error=str(error))
                directory = store.project_path(current['project_id']) / 'runs' / current['id']
                atomic_json(directory / 'error.json', {'code': getattr(error, 'code', None), 'error': str(error)})
            current = None
            if once or job_id is not None:
                return
    finally:
        for sig, handler in previous_handlers.items():
            signal.signal(sig, handler)
