"""Actual worker lifecycle and administrative access to capacity policies."""

import json
import os
from importlib import metadata
from pathlib import Path

import pytest
from aps_app.db.schema import job_resource_requests
from aps_app.jobs.job_manager import JobManager
from aps_app.jobs.queue.store import SQLQueueStore
from aps_app.jobs.worker import recover_orphans, run_worker, supervise_job
from sqlalchemy import delete, select, update

from planner.domain import DataProduct, EngineProfile, PipelineDefinition
from planner.errors import PlannerError
from planner.storage.local_project_store import ProjectStore, atomic_json


@pytest.fixture
def context(database, tmp_path, monkeypatch):
    monkeypatch.setenv('APS_DATABASE_URL', database.engine.url.render_as_string(hide_password=False))
    store = ProjectStore(tmp_path / 'data')
    project = store.create('capacity')
    project.add_item(DataProduct(name='input', format_id='fixture', data={'value': 7}))
    project.add_item(PipelineDefinition(name='graph', profile=EngineProfile(name='explicit'),
        steps={'read': {'operation': 'inspect', 'obj': '@input', 'get': 'data'}}))
    store.save(project.name, project)
    jobs = JobManager(store, queue_store=SQLQueueStore(database))
    jobs.queue.resources.configure_pool('local', capacity={'cpu_count': 1, 'rss_bytes': 512 * 1024**2, 'max_jobs': 1})
    job = jobs.enqueue(project.name, 'run_pipeline', 'graph', {'bindings': {'input': 'input'},
        'compute_budget': {'cpu_count': 1, 'rss_bytes': 256 * 1024**2, 'wall_time_s': 15., 'cpu_time_s': 15.}},
        'operator', project.fingerprint())
    return store, jobs, job


def test_docker_worker_requires_config_and_an_explicit_request(context):
    from aps_app.adapters.cli import parser
    store, jobs, job = context
    jobs.queue.resources.configure_pool('isolated', executor='docker',
        capacity={'cpu_count': 1, 'rss_bytes': 512 * 1024**2, 'max_jobs': 1})
    args = parser().parse_args(['worker', '--executor', 'docker', '--pool', 'isolated'])
    with pytest.raises(PlannerError, match='LAUNCH_CONFIG_REQUIRED'):
        run_worker(store.root, once=True, executor=args.executor, pool_id=args.pool)
    with pytest.raises(PlannerError, match='RESOURCE_EXECUTOR_MISMATCH'):
        jobs.claim(job_id=job['id'], executor='podman', pool_id=args.pool)
    assert jobs.claim(job_id=job['id'], executor='docker', pool_id=args.pool) is None
    assert jobs.claim(job_id=job['id'], pool_id='local')['id'] == job['id']


def test_docker_script_executor_is_pinned_by_the_server(monkeypatch):
    from aps_app.jobs.execution.receipt import require_executor
    from aps_app.scripts.operation import application_plugin
    monkeypatch.delenv('APS_SCRIPT_EXECUTOR', raising=False)
    assert application_plugin().operations[0][1].resource_requirements == {'executor': 'podman'}
    monkeypatch.setenv('APS_SCRIPT_EXECUTOR', 'docker')
    requirements = application_plugin().operations[0][1].resource_requirements
    assert requirements == {'executor': 'docker'}
    request = {'execution_requirements': requirements}
    require_executor(request, 'docker')
    for other in ('connected', 'offline-process', 'podman'):
        with pytest.raises(PlannerError, match='ISOLATED_EXECUTOR_REQUIRED'):
            require_executor(request, other)
    for other in ({}, {'executor': 'podman'}):
        with pytest.raises(PlannerError, match='ISOLATED_EXECUTOR_REQUIRED'):
            require_executor({'execution_requirements': other}, 'docker')
    monkeypatch.setenv('APS_SCRIPT_EXECUTOR', 'process')
    with pytest.raises(PlannerError, match='EXECUTION_REQUIREMENTS_INVALID'):
        application_plugin()


def test_verified_migration_preserves_request_and_separate_worker_releases_capacity(context):
    import aps_app
    store, jobs, job = context
    original = jobs.read_request(job)
    with jobs.queue.database.transaction(write=True) as connection:
        connection.execute(delete(job_resource_requests).where(job_resource_requests.c.job_id == job['id']))
    assert jobs.index_resources()[0]['status'] == 'verified'
    with jobs.queue.database.transaction() as connection:
        assert connection.execute(select(job_resource_requests)).first() is None
    assert jobs.index_resources(apply=True)[0]['status'] == 'indexed'
    assert jobs.read_request(job) == original
    try:
        installed = Path(metadata.distribution('aps-app').locate_file('aps_app/__init__.py')).resolve()
    except metadata.PackageNotFoundError:
        installed = None
    executor = 'offline-process' if installed == Path(aps_app.__file__).resolve() else 'connected'
    run_worker(store.root, once=True, job_id=job['id'], executor=executor)
    final = jobs.get(job['id'])
    assert final['status'] == 'COMPLETE', final
    assert final['executor_stopped_at'] is not None
    assert final['resource_allocation']['released_at'] is not None
    assert jobs.queue.resources.snapshot()['pools'][0]['reserved'] == {'cpu_count': 0, 'rss_bytes': 0, 'max_jobs': 0}
    manifest = store.open(job['project_id']).get_item(job['id'])
    assert manifest.provenance['resource_allocation']['pool_id'] == 'local'
    assert manifest.provenance['resource_allocation']['released_at'] is None
    directory = store.project_path(job['project_id']) / 'runs' / job['id']
    receipt = json.loads((directory / 'execution-receipt.json').read_text())
    assert receipt['resource_allocation']['rss_bytes'] == 256 * 1024**2
    assert receipt['process_finished'] and receipt['exit_code'] == 0


def test_prelaunch_failure_releases_reservation_and_prevents_late_start(context):
    store, jobs, job = context
    claim = jobs.claim(job_id=job['id'])
    with pytest.raises(PlannerError, match='JOB_EXECUTOR_INVALID'):
        supervise_job(store, jobs, claim, executor='invalid')
    assert jobs.queue.resources.snapshot()['pools'][0]['reserved']['max_jobs'] == 0
    with pytest.raises(PlannerError, match='JOB_EXECUTOR_STOPPED'):
        jobs.queue.check_claim(job['id'], claim['token'])


def test_impossible_budget_creates_neither_job_nor_run_directory(context):
    store, jobs, job = context
    project = store.open(job['project_id'])
    directory = store.project_path(project.name) / 'runs'
    before = set(directory.iterdir())
    with pytest.raises(PlannerError, match='RESOURCE_REQUEST_EXCEEDS_POOLS'):
        jobs.enqueue(project.name, 'run_pipeline', 'graph', {'bindings': {'input': 'input'},
            'compute_budget': {'rss_bytes': 513 * 1024**2}}, 'operator', project.fingerprint())
    assert set(directory.iterdir()) == before
    assert len(jobs.list()) == 1


def test_resource_admin_http_denies_other_users_and_checks_revision(tmp_path, database, monkeypatch):
    from aps_app.adapters.web.api import create_app
    from fastapi.testclient import TestClient
    monkeypatch.setenv('APS_DATABASE_URL', database.engine.url.render_as_string(hide_password=False))
    app = create_app(tmp_path, plugins=(), allow_insecure_lan=True, allowed_hosts=['testserver'])
    for name, role in [('owner', 'admin'), ('reader', 'viewer')]:
        app.state.auth.create_user(name, 'resource-test-password', role)
    with TestClient(app) as owner, TestClient(app) as reader:
        for client, name in [(owner, 'owner'), (reader, 'reader')]:
            answer = client.post('/api/session/login', json={'username': name, 'password': 'resource-test-password'})
            client.headers['x-csrf-token'] = answer.json()['csrf_token']
        settings = {'capacity': {'cpu_count': 1, 'rss_bytes': 512 * 1024**2, 'max_jobs': 1}, 'expected_revision': 0}
        assert reader.get('/api/admin/resource-pools').status_code == 403
        assert reader.put('/api/admin/resource-pools/local', json=settings).status_code == 403
        assert owner.put('/api/admin/resource-pools/local', json=settings).status_code == 200
        assert owner.put('/api/admin/resource-pools/local', json=settings).status_code == 409
        assert owner.put('/api/admin/resource-quotas/user/user-id', json=settings).status_code == 200
        assert owner.get('/api/admin/resource-pools').json()['quotas'][0]['subject'] == 'user-id'
        owner.headers.pop('x-csrf-token')
        assert owner.put('/api/admin/resource-pools/local', json=settings | {'expected_revision': 1}).status_code == 403


def test_uncertain_executor_stop_retains_reservation(context, monkeypatch):
    store, jobs, job = context
    claim = jobs.claim(job_id=job['id'])
    def uncertain(*_args, lifecycle, **_kwargs):
        lifecycle['launch_attempted'] = True
        raise PlannerError('0538_JOB_EXECUTOR_NOT_STOPPED', 'fixture: launcher cannot prove stop')
    monkeypatch.setattr('aps_app.jobs.worker._supervise_job', uncertain)
    with pytest.raises(PlannerError, match='JOB_EXECUTOR_NOT_STOPPED'):
        supervise_job(store, jobs, claim)
    assert jobs.queue.resources.snapshot()['pools'][0]['reserved']['max_jobs'] == 1
    assert jobs.get(job['id'])['executor_stopped_at'] is None


def test_expired_prelaunch_claim_is_paused_after_stop_proof(context, monkeypatch):
    from aps_app.db.schema import job_leases
    store, jobs, job = context
    def expire_before_start(*_args, **_kwargs):
        with jobs.queue.database.transaction(write=True) as connection:
            connection.execute(update(job_leases).where(job_leases.c.job_id == job['id']).values(deadline=0.))
        raise PlannerError('0546_JOB_LEASE_EXPIRED', 'fixture: preparation outlasted lease')
    monkeypatch.setattr('aps_app.jobs.worker._supervise_job', expire_before_start)
    run_worker(store.root, once=True, job_id=job['id'])
    final = jobs.get(job['id'])
    assert final['status'] == 'PAUSED' and final['executor_stopped_at'] is not None
    assert jobs.queue.resources.snapshot()['pools'][0]['reserved']['max_jobs'] == 0


def test_recovery_respects_a_live_claim_before_worker_start(context):
    from aps_app.db.schema import jobs as rows
    store, manager, job = context
    claim = manager.claim(job_id=job['id'])
    with manager.queue.database.transaction(write=True) as connection:
        connection.execute(update(rows).where(rows.c.id == job['id']).values(updated_at='2000-01-01T00:00:00+00:00'))
    assert recover_orphans(manager, pool_id='local') == []
    assert manager.queue.check_claim(job['id'],claim['token'])['fencing_token'] == claim['fencing_token']


def test_orphan_release_requires_the_matching_host_and_attempt(context):
    from aps_app.db.schema import jobs as rows
    store, jobs, job = context
    claim = jobs.claim(job_id=job['id'])
    jobs.update(job['id'], claim['token'], status='COMPLETE')
    with jobs.queue.database.transaction(write=True) as connection:
        connection.execute(update(rows).where(rows.c.id == job['id']).values(updated_at='2000-01-01T00:00:00+00:00'))
    directory = store.project_path(job['project_id']) / 'runs' / job['id']
    saved = {'marker': 'resource-recovery-fixture-' + job['id'], 'generation': claim['fencing_token'],
             'host_boot': 'another-host', 'pid_namespace': os.readlink('/proc/self/ns/pid')}
    atomic_json(directory / 'process-claim.json', saved)
    assert recover_orphans(jobs, pool_id='local') == []
    assert jobs.queue.resources.snapshot()['pools'][0]['reserved']['max_jobs'] == 1
    saved['host_boot'] = Path('/proc/sys/kernel/random/boot_id').read_text().strip()
    saved['pid_namespace'] = 'another-namespace'
    atomic_json(directory / 'process-claim.json', saved)
    assert recover_orphans(jobs, pool_id='local') == []
    saved['pid_namespace'] = os.readlink('/proc/self/ns/pid')
    atomic_json(directory / 'process-claim.json', saved)
    assert recover_orphans(jobs, pool_id='other') == []
    assert recover_orphans(jobs, pool_id='local') == [job['id']]
    assert jobs.queue.resources.snapshot()['pools'][0]['reserved']['max_jobs'] == 0
