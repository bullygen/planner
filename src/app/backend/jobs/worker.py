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
from aps_app import PACKAGE_ROOT
from aps_app.jobs import CONTAINER_EXECUTORS
from aps_app.jobs.compute_budget import ProcessMonitor, resolve_limits
from aps_app.jobs.execution.invocation import CONTROL_TIMEOUT, job_failure
from aps_app.jobs.job_manager import JobManager
from planner.errors import PlannerError
from planner.storage.local_project_store import ProjectStore, atomic_json


def recover_orphans(jobs, *, pool_id=None):
    """Не перехватывать живой claim другого worker; умерший job оставить PAUSED для resume."""
    recovered = []
    for job in jobs.list():
        if not job['token'] or job.get('executor_stopped_at') is not None:
            continue
        if job['status'] == 'RUNNING' and job.get('lease_expires_at') is not None and job['lease_expires_at'] > jobs.queue.clock():
            continue
        allocation = job.get('resource_allocation')
        if allocation is not None and allocation['pool_id'] != pool_id:
            continue
        directory = jobs.store.project_path(job['project_id']) / 'runs' / job['id']
        if (directory / 'container-claim.json').exists():
            # A missing host Python PID is never proof that a container stopped.
            continue
        alive = False
        if job["pid"]:
            try:
                command = (Path("/proc") / str(job["pid"]) / "cmdline").read_bytes().split(b"\0")
                alive = job["id"].encode() in command and job["token"].encode() in command
            except (FileNotFoundError, ProcessLookupError):
                pass
            except OSError:
                continue  # The process could not be inspected on this host.
        # Между claim и Popen есть короткое окно. Свежий claim не считаем orphan.
        from datetime import datetime
        age = (datetime.now(UTC) - datetime.fromisoformat(job["updated_at"])).total_seconds()
        if not alive and age > 60:
            claim = directory / "process-claim.json"
            if claim.exists():
                saved = json.loads(claim.read_text())
                if allocation is not None and not {'host_boot', 'generation', 'pid_namespace'} <= saved.keys():
                    continue
                if ('host_boot' in saved and saved['host_boot'] != Path('/proc/sys/kernel/random/boot_id').read_text().strip()
                        or 'generation' in saved and saved['generation'] != job['fencing_token']
                        or 'pid_namespace' in saved and saved['pid_namespace'] != os.readlink('/proc/self/ns/pid')):
                    continue  # A different host/attempt must be reconciled by its own launcher.
                marker = saved['marker']
                # Остановка по сохранённому marker не зависит от новой политики.
                ProcessMonitor(None, marker, directory, {}).terminate()
            from aps_app.jobs.execution.publication import reconcile_completion
            try:
                completed = reconcile_completion(jobs.store, jobs, job)
            except PlannerError as error:
                jobs.queue.update(job['id'], job['token'], {'status': 'FAILED', 'error': str(error)}, allow_expired=True)
                atomic_json(directory / 'error.json', {'code': error.code, 'error': str(error)})
                jobs.queue.release_resources(job['id'], job['token'], job['fencing_token'], executor_stopped=True,
                    receipt={'reason': 'local_orphan_invalid_publication'})
                recovered.append(job['id'])
                continue
            if completed or job['status'] != 'RUNNING':
                jobs.queue.release_resources(job['id'], job['token'], job['fencing_token'], executor_stopped=True,
                    receipt={'reason': 'local_orphan_process_tree_stopped', 'marker': saved['marker'] if claim.exists() else None})
                recovered.append(job['id'])
                continue
            jobs.queue.recover_stopped(job['id'], job['token'], job.get('fencing_token', 0),
                                       executor_stopped=True,
                                       external_outcome_unknown=(directory / 'external-effect.json').exists())
            recovered.append(job["id"])
    return recovered


def supervise_job(store, jobs, current, *, executor='connected', container_executor=None):
    """Capacity is released only after this supervisor proves process-tree termination."""
    lifecycle = {'launch_attempted': False, 'stopped': False}
    from aps_app.jobs.queue.claim_keeper import ClaimKeeper
    from aps_app.jobs.execution.invocation import JobInterrupted
    directory = store.project_path(current['project_id']) / 'runs' / current['id']
    try:
        with ClaimKeeper(jobs, current, directory) as keeper:
            try:
                if executor in CONTAINER_EXECUTORS:
                    from aps_app.jobs.offline.container_worker import supervise_container
                    return supervise_container(store, jobs, current, keeper, lifecycle, container_executor)
                return _supervise_job(store, jobs, current, executor=executor, lifecycle=lifecycle, keeper=keeper)
            except JobInterrupted as interruption:
                keeper.finish_preparation()
                jobs.queue.update(current['id'], current['token'], {'status': interruption.state}, allow_expired=True)
    finally:
        if not lifecycle['launch_attempted'] or lifecycle['stopped']:
            jobs.queue.release_resources(current['id'], current['token'], current['fencing_token'],
                executor_stopped=True, receipt={'reason': 'container_stop_proved' if lifecycle.get('stop_receipt') else
                    'process_tree_stopped' if lifecycle['stopped'] else 'not_started',
                    'executor': executor, 'marker': lifecycle.get('marker'), 'exit_code': lifecycle.get('exit_code'),
                    **({'launcher': lifecycle['stop_receipt']} if lifecycle.get('stop_receipt') else {})})


def _supervise_job(store, jobs, current, *, executor, lifecycle, keeper):
    """Принудительный предел снаружи native/GDS/PyTorch и сохранение usage при resume."""
    directory = store.project_path(current["project_id"]) / "runs" / current["id"]
    request = jobs.read_request(current, control=keeper.check)
    from aps_app.jobs.execution.receipt import admit_requirements, publish_receipt, require_executor
    requirements = request.get('execution_requirements', {})
    sandbox = requirements.get('executor') == 'sandbox'
    if sandbox and executor == 'connected':
        executor = 'offline-process'
    require_executor(request, executor)
    from aps_app.jobs.execution.publication import reconcile_completion, require_retry_safe
    if reconcile_completion(store, jobs, current, request=request):
        return
    if (directory / 'container-claim.json').exists():
        raise PlannerError('LAUNCH_EXECUTOR_REQUIRED', 'Для возобновления задания нужен контейнерный исполнитель')
    require_retry_safe(directory)
    kind = current['execution_kind']
    limits = resolve_limits(current["attributes"].get("compute_budget"), data_root=store.root, kind=kind, snapshot=True)
    admit_requirements(requirements, limits)
    allocation = current.get('resource_allocation')
    if allocation is not None and (allocation['released_at'] is not None or
            any(allocation[key] != limits[key] for key in ('cpu_count', 'rss_bytes'))):
        raise PlannerError('RESOURCE_REQUEST_CHANGED', 'Выделение ресурсов не соответствует бюджету запуска')
    if executor not in {'connected', 'offline-process'}:
        raise PlannerError('JOB_EXECUTOR_INVALID', 'Неизвестный исполнитель задания')
    marker = uuid.uuid4().hex
    lifecycle['marker'] = marker
    atomic_json(directory / "process-claim.json", {"marker": marker, "limits": limits,
        'generation': current['fencing_token'], 'host_boot': Path('/proc/sys/kernel/random/boot_id').read_text().strip(),
        'pid_namespace': os.readlink('/proc/self/ns/pid')})
    forced = None
    with (directory / "worker.log").open("ab") as log:
        environment = dict(os.environ, MISSION_PLANNER_DATA=str(store.root), MISSION_PLANNER_JOB_MARKER=marker,
                           MISSION_PLANNER_EXPECTED_PACKAGE_ROOT=str(PACKAGE_ROOT),
                           APS_EXPECTED_PLANNER_ROOT=str(Path(planner.__file__).resolve().parent),
                           MISSION_PLANNER_PROCESS_CPUS=str(int(limits["cpu_count"])),
                           MPLCONFIGDIR=str(directory / "tmp" / "matplotlib"))
        environment.update({key: str(requirements.get('blas_threads', int(limits["cpu_count"]))) for key in
            ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS", "CMAKE_BUILD_PARALLEL_LEVEL")})
        if requirements.get('gpu_count') == 0:
            environment['CUDA_VISIBLE_DEVICES'] = ''
        command = [sys.executable, "-m", "aps_app.jobs.job_entrypoint",
            "--data-root", str(store.root), "--job", current["id"], "--token", current["token"]]
        if executor == 'offline-process':
            from aps_app.jobs.offline_process import prepare_process
            command, environment, inputs, work = prepare_process(store, jobs, current, directory, limits, requirements,
                marker, control=keeper.check)
        keeper.check()
        jobs.queue.check_claim(current['id'], current['token'], generation=current['fencing_token'])
        try:
            with jobs.publication_guard(current['id'], current['token'], generation=current['fencing_token']) as owned:
                from aps_app.jobs.execution.invocation import JobInterrupted
                if owned['requested']:
                    raise JobInterrupted('PAUSED' if owned['requested'] == 'pause' else 'CANCELLED')
                keeper.finish_preparation(guarded=True)
                lifecycle['launch_attempted'] = True
                process = subprocess.Popen(command,
                    stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True,
                    env=environment)
        except OSError:
            lifecycle['stopped'] = True  # Popen reaps its failed child before raising an OS startup error.
            raise
        monitor = ProcessMonitor(process, marker, directory, limits)
        save_usage, requested_at = 0., None
        try:
            jobs.update(current["id"], current["token"], pid=process.pid)
            while process.poll() is None:
                usage = monitor.sample()
                keeper.check(controls=False, budget=False)  # ProcessMonitor owns running-process budget outcomes.
                budget_error = monitor.exceeded(usage)
                state = jobs.get(current["id"])
                if executor == 'offline-process':
                    from aps_app.jobs.offline_process import control_process
                    control_process(work, state['requested'])
                if state["requested"] and requested_at is None:
                    requested_at = time.monotonic()
                if budget_error:
                    forced = ("FAILED", "0212_COMPUTE_BUDGET_EXHAUSTED: " + budget_error)
                elif requested_at is not None and time.monotonic() - requested_at >= limits["cancel_grace_s"]:
                    forced = ("PAUSED" if state["requested"] == "pause" else "CANCELLED",
                              CONTROL_TIMEOUT)
                if forced:
                    monitor.terminate()
                    break
                now = time.monotonic()
                if now - save_usage >= 1:
                    atomic_json(directory / "usage.json", usage)
                    if executor == 'offline-process' and (work / 'run/progress.json').exists():
                        from aps_app.jobs.offline.bundle import read_json
                        jobs.update(current['id'], current['token'],
                                    progress=read_json(work, 'run/progress.json', max_bytes=1024**2))
                    save_usage = now
                time.sleep(.2)
        except Exception as error:
            if forced is None and process.poll() is None:
                forced = ('FAILED', str(job_failure(error, 'supervise')))
            raise
        finally:
            usage = monitor.sample()
            monitor.terminate()  # включая native setsid после завершения Python parent
            process.wait()
            lifecycle.update(stopped=True, exit_code=process.returncode)
            usage = usage | {"exit_code": process.returncode, "forced_stop": forced[1] if forced else None}
            atomic_json(directory / "usage.json", usage)
        if executor == 'offline-process':
            from aps_app.jobs.offline_process import copy_evidence
            copy_evidence(work, directory)
            if sandbox and work.is_dir():
                from aps_app.scripts.collection import copy_logs
                copy_logs(work, directory)
            if not forced and (work / 'output.json').exists():
                from aps_app.jobs.offline.output_collector import collect_bundle
                collect_bundle(store, jobs, current, inputs, work, executor_stopped=True, release_inputs=True)
        final = jobs.get(current["id"])
        completed = reconcile_completion(store, jobs, final, request=request) if final['status'] != 'COMPLETE' else True
        if not completed and (forced or final["status"] == "RUNNING"):
            status, error = forced or ("PAUSED", f"1892_JOB_PROCESS_INTERRUPTED: Процесс прерван (exit={process.returncode}); доступен resume")
            jobs.update(current["id"], current["token"], status=status, error=error)
            manifest_path = directory / "manifest.json"
            if manifest_path.exists():
                from aps_app.jobs.job_manager import utc_now
                manifest = json.loads(manifest_path.read_text())
                manifest.update(state=status, finished_at=utc_now())
                manifest["provenance"] = dict(manifest.get("provenance", {}), supervisor_stop=error)
                atomic_json(manifest_path, manifest)
        publish_receipt(store, current, jobs.get(current['id']), directory, usage, requirements=requirements)


def wait_for_job(jobs, job):
    """Run only the submitted job in its assigned queue, or wait for its current worker."""
    while (state := jobs.get(job['id']))['status'] in {'QUEUED', 'RUNNING'}:
        if state['status'] == 'QUEUED':
            run_worker(jobs.store.root, kind=job['execution_kind'], once=True, job_id=job['id'])
        else:
            time.sleep(.2)
    return state


def run_worker(data_root, *, kind="worker", once=False, job_id=None, executor='connected', pool_id=None, launcher_config=None):
    """Worker не делает fork живого MSB graph; child заново открывает immutable snapshot."""
    store, stopping = ProjectStore(data_root), False
    container_executor = None
    if executor in CONTAINER_EXECUTORS:
        if launcher_config is None:
            raise PlannerError('LAUNCH_CONFIG_REQUIRED', 'Для контейнерного исполнителя нужна конфигурация запуска')
        from aps_app.jobs.offline.container_executor import ContainerExecutor
        container_executor = ContainerExecutor.from_config(launcher_config, executor=executor)
    jobs = JobManager(store)
    with jobs.queue.database.transaction() as connection:
        selected_pool = jobs.queue.resources.worker_pool(connection, pool_id, executor)
    pool_id = selected_pool['id'] if selected_pool else None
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
        if container_executor is not None:
            from aps_app.jobs.offline.container_worker import recover_containers
            recover_containers(jobs, container_executor, pool_id=pool_id)
        recover_orphans(jobs, pool_id=pool_id)
        recovered_at = time.monotonic()
        while not stopping:
            if time.monotonic() - recovered_at >= 30:
                if container_executor is not None:
                    recover_containers(jobs, container_executor, pool_id=pool_id)
                recover_orphans(jobs, pool_id=pool_id)
                recovered_at = time.monotonic()
            current = jobs.claim(kind=kind, job_id=job_id, pool_id=pool_id, executor=executor)
            if current is None:
                if once or job_id is not None:
                    return
                time.sleep(.5)
                continue
            try:
                supervise_job(store, jobs, current, executor=executor, container_executor=container_executor)
            except Exception as error:  # noqa: BLE001 - keep the supervisor alive after arbitrary child/provider failures
                # Сервер мог измениться после enqueue/resume. Недоступная
                # ёмкость до Popen не должна лишать snapshot возможности resume.
                failure = job_failure(error, 'supervise')
                waiting_for_resources = failure.code in {
                    "1026_RESOURCE_CAPACITY_EXCEEDED", "1028_RESOURCE_CAPS_INVALID", '0546_JOB_LEASE_EXPIRED'}
                observed = jobs.get(current['id'])
                if observed['token'] != current['token'] or observed['fencing_token'] != current['fencing_token']:
                    # A late supervisor must not alter the next attempt's files or state.
                    current = None
                    if once or job_id is not None:
                        return
                    continue
                jobs.queue.update(current['id'], current['token'],
                    {'status': 'PAUSED' if waiting_for_resources and observed.get('executor_stopped_at') else 'FAILED',
                     'error': str(failure)}, allow_expired=True)
                directory = store.project_path(current['project_id']) / 'runs' / current['id']
                atomic_json(directory / 'error.json', {'code': failure.code, 'error': str(failure)})
            current = None
            if once or job_id is not None:
                return
    finally:
        for sig, handler in previous_handlers.items():
            signal.signal(sig, handler)
