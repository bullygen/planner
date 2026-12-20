"""Supervise signed container attempts through the existing queue and collector."""

import time
from pathlib import Path

from aps_app.jobs.offline.bundle import read_json
from aps_app.jobs.offline.container_executor import CLAIM, claim_file
from aps_app.jobs.execution.invocation import CONTROL_TIMEOUT, job_failure
from aps_app.jobs.execution.publication import reconcile_completion, require_retry_safe
from aps_app.jobs.offline_process import control_process, copy_evidence
from planner.errors import PlannerError
from planner.storage.local_project_store import atomic_json, digest


def exhausted(keeper, limits, receipt):
    wall = keeper.previous.get('wall_time_s', 0.) + time.monotonic() - keeper.started
    usage = receipt.get('usage')
    if wall >= limits['wall_time_s'] or usage and keeper.previous.get('cpu_time_s', 0.) + usage['cpu_time_s'] >= limits['cpu_time_s']:
        return '0212_COMPUTE_BUDGET_EXHAUSTED: container wall/CPU budget'
    if usage and usage['oom_kill']:
        return '0212_COMPUTE_BUDGET_EXHAUSTED: kernel OOM kill'
    return None


def usage_snapshot(claim, receipt):
    """Never reset consumed budget after a supervisor crash or an unknown final counter."""
    prior = claim.get('prior_usage', {})
    same_boot = claim['coordinator_boot'] == Path('/proc/sys/kernel/random/boot_id').read_text().strip()
    wall = (prior['wall_time_s'] + time.monotonic() - claim['started_monotonic']
            if same_boot and prior.get('wall_time_s') is not None and 'started_monotonic' in claim else None)
    measured = receipt.get('usage')
    never_started = receipt.get('stop_proof', {}).get('method') in {'no-create-intent', 'unstarted-container-removed'}
    cpu = (prior['cpu_time_s'] + (measured['cpu_time_s'] if measured else 0.)
           if prior.get('cpu_time_s') is not None and (measured or never_started) else None)
    return {'wall_time_s': wall, 'cpu_time_s': cpu,
        'cpu_accounting_complete': cpu is not None and prior.get('cpu_accounting_complete') is True
                                   and (receipt.get('usage_final') is True or never_started),
        'memory_peak_bytes': measured['memory_peak_bytes'] if measured else None,
        'accounting': 'kernel cgroup CPU/memory including cache; recovery wall includes unobserved downtime; unavailable final counters remain incomplete',
        'kernel_final_sample': receipt.get('usage_final', False)}


def supervise_container(store, jobs, job, keeper, lifecycle, executor):
    if executor is None:
        raise PlannerError('LAUNCH_CONFIG_REQUIRED', 'Для запуска контейнера задайте конфигурацию на сервере')
    directory = store.project_path(job['project_id']) / 'runs' / job['id']
    request = jobs.read_request(job, control=keeper.check)
    from aps_app.jobs.execution.receipt import require_executor
    require_executor(request, executor.launcher.policy.executor)
    if reconcile_completion(store, jobs, job, request=request):
        return
    require_retry_safe(directory)
    from aps_app.jobs.compute_budget import resolve_limits
    from aps_app.jobs.execution.receipt import admit_requirements
    limits = resolve_limits(job['attributes']['compute_budget'], data_root=store.root, kind=job['execution_kind'], snapshot=True)
    requirements = request.get('execution_requirements', {})
    admit_requirements(requirements, limits)
    if requirements.get('disk_bytes') and requirements.get('disk_policy') != 'monitored':
        raise PlannerError('DISK_ADMISSION_UNAVAILABLE', 'Launcher ещё не подтверждает запрошенный предел диска')
    if requirements.get('blas_threads', int(limits['cpu_count'])) != int(limits['cpu_count']):
        raise PlannerError('LAUNCH_THREAD_POLICY_UNSUPPORTED', 'Этот профиль закрепляет BLAS threads равным CPU count')
    allocation = job.get('resource_allocation')
    if allocation and (allocation['released_at'] is not None or any(allocation[key] != limits[key] for key in ('cpu_count', 'rss_bytes'))):
        raise PlannerError('RESOURCE_REQUEST_CHANGED', 'Выделение ресурсов не соответствует бюджету контейнера')
    claim = executor.prepare(store, jobs, job, keeper)
    lifecycle['launch_attempted'] = True
    work = executor.paths(claim['binding'])['workspace'] / 'work'
    receipt, forced, requested_at, disk = None, None, None, None
    def check_disk():
        nonlocal disk
        if requirements.get('disk_bytes'):
            from aps_app.jobs.queue.disk_usage import measure
            value = measure(executor.paths(claim['binding']).values(), limit=requirements['disk_bytes'])
            disk = value
            if value['over_limit']:
                raise PlannerError('JOB_DISK_LIMIT', 'Задание превысило monitored disk limit')
            return value
        return None
    try:
        keeper.check()
        disk = check_disk()
        jobs.queue.check_claim(job['id'], job['token'], generation=job['fencing_token'])
        keeper.finish_preparation()
        receipt = executor.observe(store, job, claim, 'start')
        while receipt['phase'] != 'STOPPED':
            keeper.check(controls=False, budget=False)
            disk = check_disk()
            current = jobs.get(job['id'])
            control_process(work, current['requested'])
            if current['requested'] and requested_at is None:
                requested_at = time.monotonic()
            usage = receipt.get('usage')
            if receipt['gate_opened'] and usage is None:
                raise PlannerError('LAUNCH_USAGE_UNCONFIRMED', 'Разрешённый контейнер не предоставил kernel counters')
            if problem := exhausted(keeper, limits, receipt):
                forced = ('FAILED', problem)
            elif requested_at is not None and time.monotonic() - requested_at >= limits['cancel_grace_s']:
                forced = ('PAUSED' if current['requested'] == 'pause' else 'CANCELLED', CONTROL_TIMEOUT)
            if forced:
                receipt = executor.observe(store, job, claim, 'stop')
            else:
                time.sleep(.2)
                receipt = executor.observe(store, job, claim, 'inspect')
        lifecycle.update(stopped=True, stop_receipt=receipt)
        disk = check_disk()
        if forced is None and (problem := exhausted(keeper, limits, receipt)):
            forced = ('FAILED', problem)
        copy_evidence(work, directory)
        if forced:
            jobs.update(job['id'], job['token'], status=forced[0], error=forced[1])
        elif (work / 'output.json').is_file():
            try:
                executor.collect(store, jobs, job, claim, receipt)
            except Exception:
                # A project commit may precede a lost SQL acknowledgement.
                if not reconcile_completion(store, jobs, job, request=request):
                    raise
        else:
            jobs.update(job['id'], job['token'], status='FAILED', error='1822_JOB_OUTPUT_MISSING: container stopped without output receipt')
    finally:
        if not lifecycle['stopped']:
            receipt = executor.observe(store, job, claim, 'stop')
            if receipt['phase'] != 'STOPPED':
                raise PlannerError('LAUNCH_STOP_UNCONFIRMED', 'Ресурсы удерживаются до подтверждения остановки')
            lifecycle.update(stopped=True, stop_receipt=receipt)
        keeper.finish_preparation()
        if request['operation'] == 'run_script' and work.is_dir():
            from aps_app.scripts.collection import copy_logs
            copy_logs(work, directory)
        usage = usage_snapshot(claim, receipt) | {
            'preparation_wall_time_s': read_json(directory, 'usage.json').get('preparation_wall_time_s', 0.)}
        atomic_json(directory / 'usage.json', usage)
        evidence = {'schema_version': 'container-execution-receipt-1.0', 'job_id': job['id'],
            'fencing_token': job['fencing_token'], 'request_sha256': claim['binding']['request_sha256'],
            'process_finished': True, 'launcher': receipt, 'resource_usage': usage,
            'limits': limits, 'forced_stop': forced[1] if forced else None,
            'disk_usage': disk, 'disk_accounting': 'monitored; overshoot between samples possible; not hard quota' if disk else 'not_measured',
            'gpu_accounting': 'not_requested; CUDA disabled by launch policy'}
        evidence['receipt_hash'] = digest(evidence)
        atomic_json(directory / 'execution-receipt.json', evidence)


def recover_containers(jobs, executor, *, pool_id=None):
    """Lease loss allows stopping; only launcher proof allows releasing capacity."""
    recovered = []
    for job in jobs.list():
        if (not job['token'] or job.get('lease_expires_at') is None
                or job['lease_expires_at'] > jobs.queue.clock()
                or job.get('executor_stopped_at') is not None and job['status'] in {'COMPLETE', 'QUEUED', 'WAITING_RESOURCE'}):
            continue
        allocation = job.get('resource_allocation')
        if allocation is not None and allocation['pool_id'] != pool_id:
            continue
        directory = jobs.store.project_path(job['project_id']) / 'runs' / job['id']
        if not (directory / CLAIM).exists():
            continue
        try:
            if _recover_container(jobs, executor, job, directory):
                recovered.append(job['id'])
        except Exception as error:  # noqa: BLE001 - one unresolved executor cannot stop unrelated queue work
            try:
                with jobs.publication_guard(job['id'], job['token'], generation=job['fencing_token'],
                                             allow_expired=True, allow_terminal=True):
                    failure = job_failure(error, 'recover')
                    atomic_json(directory / 'container-recovery-error.json',
                                {'code': failure.code, 'message': str(failure)})
            except PlannerError:
                pass  # A newer generation owns this job; never alter its evidence.
    return recovered


def _recover_container(jobs, executor, job, directory):
    request = jobs.read_request(job)
    if job.get('executor_stopped_at') is not None:
        return job['status'] not in {'COMPLETE', 'QUEUED', 'WAITING_RESOURCE'} and reconcile_completion(jobs.store, jobs, job, request=request)
    claim = read_json(directory, claim_file(job['fencing_token']), max_bytes=65536)
    if (claim.get('format_id') != 'aps-container-claim-1.0' or claim['binding']['job_id'] != job['id']
            or claim['binding']['generation'] != job['fencing_token']
            or claim['binding']['request_sha256'] != digest(request)):
        raise PlannerError('LAUNCH_INPUT_CHANGED', 'Сохранённая попытка не совпадает с текущим claim')
    receipt = executor.observe(jobs.store, job, claim, 'stop')
    if receipt['phase'] != 'STOPPED':
        return False
    usage = usage_snapshot(claim, receipt)
    atomic_json(directory / 'usage.json', usage)
    completed = reconcile_completion(jobs.store, jobs, job, request=request)
    if not completed and job['status'] == 'RUNNING':
        jobs.queue.recover_stopped(job['id'], job['token'], job['fencing_token'], executor_stopped=True,
            external_outcome_unknown=request.get('retry_policy') == 'manual',
            stop_receipt={'reason': 'container_stop_proved', 'launcher': receipt})
        if usage['wall_time_s'] is None or not usage['cpu_accounting_complete']:
            jobs.queue.update(job['id'], job['token'], {'error': '0555_JOB_USAGE_UNCONFIRMED: final budget accounting unavailable; automatic resume denied'},
                              allow_expired=True)
    jobs.queue.release_resources(job['id'], job['token'], job['fencing_token'], executor_stopped=True,
        receipt={'reason': 'container_stop_proved', 'launcher': receipt})
    return True
