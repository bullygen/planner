"""Изменение серверных ресурсов на сохранённых политиках/jobs, без расчётов."""

import copy
import json

import pytest

from aps_app.jobs.compute_budget import default_limits, resolve_limits, validate_limits
from aps_app.jobs.job_manager import JobManager
from aps_app.jobs.queue.resource_policy import policy_status, resource_ceilings, update_policy
from planner.domain import EngineProfile, PipelineDefinition
from planner.errors import PlannerError
from planner.storage.local_project_store import ProjectStore


@pytest.fixture
def capacities(monkeypatch):
    caps = {kind: {'rss_bytes': 16 * 1024**3, 'cpu_count': 8} for kind in ('worker', 'trainer')}
    monkeypatch.setenv('MISSION_PLANNER_RESOURCE_CAPS', json.dumps(caps))
    monkeypatch.delenv('MISSION_PLANNER_JOB_LIMITS', raising=False)
    return caps


def queued(store, operation='run_pipeline'):
    """Записать малую MSB сущность и snapshot в очередь, не выполняя операцию."""
    project = store.create('fixture')
    project.add_item(PipelineDefinition(name='input', profile=EngineProfile(name='queue'), steps={'read': {'operation': 'inspect', 'obj': None, 'get_name': {}}}))
    store.save('fixture', project)
    jobs = JobManager(store)
    return jobs, jobs.enqueue('fixture', operation, 'input', {}, 'operator', project.fingerprint())


def test_saved_policy_reports_capacity_reduction_without_rewriting_it(tmp_path, capacities, monkeypatch):
    from contextlib import closing
    from sqlalchemy import select
    from aps_app.db.database import Database
    from aps_app.db.schema import installation_settings

    def stored_policy():
        with closing(Database.for_root(tmp_path, migrate=False)) as db, db.transaction() as connection:
            return connection.execute(select(installation_settings.c.value).where(
                installation_settings.c.name == 'resource-policy')).scalar_one()

    original = policy_status(tmp_path)
    saved = update_policy(tmp_path, original['policies'], original['revision'])
    before = stored_policy()
    assert json.loads(before)['policies'] == saved['policies']
    capacities['worker'] = {'rss_bytes': 1024**3, 'cpu_count': 1}
    monkeypatch.setenv('MISSION_PLANNER_RESOURCE_CAPS', json.dumps(capacities))
    status = policy_status(tmp_path)
    assert status['policies'] == saved['policies'] and status['revision'] == saved['revision']
    assert status['over_capacity'] == {
        'worker': {'rss_bytes': {'requested': 8 * 1024**3, 'limit': 1024**3}}, 'trainer': {}}
    assert stored_policy() == before
    with pytest.raises(PlannerError, match='RESOURCE_CAPACITY_EXCEEDED'):
        resolve_limits(data_root=tmp_path)
    assert resolve_limits({'rss_bytes': 1024**3}, data_root=tmp_path)['rss_bytes'] == 1024**3


@pytest.mark.parametrize('operation,kind', [('run_pipeline', 'worker'), ('run_training_pipeline', 'trainer')])
def test_resume_rejection_preserves_pause_and_all_snapshot_files(tmp_path, capacities, monkeypatch, operation, kind):
    store = ProjectStore(tmp_path)
    jobs, job = queued(store, operation)
    paused = jobs.request(job['id'], 'pause')
    directory = store.project_path('fixture') / 'runs' / job['id']
    (directory / 'checkpoint.json').write_text('{"finished_steps":2}')
    (directory / 'usage.json').write_text('{"wall_time_s":5}')
    before = {path.name: path.read_bytes() for path in directory.iterdir() if path.is_file()}
    capacities[kind]['rss_bytes'] = 1024**3
    monkeypatch.setenv('MISSION_PLANNER_RESOURCE_CAPS', json.dumps(capacities))
    with pytest.raises(PlannerError, match='RESOURCE_CAPACITY_EXCEEDED'):
        jobs.request(job['id'], 'resume')
    assert jobs.get(job['id']) == paused
    assert {path.name: path.read_bytes() for path in directory.iterdir() if path.is_file()} == before
    capacities[kind]['rss_bytes'] = 16 * 1024**3
    monkeypatch.setenv('MISSION_PLANNER_RESOURCE_CAPS', json.dumps(capacities))
    resumed = jobs.request(job['id'], 'resume')
    assert resumed['status'] == 'QUEUED' and resumed['attributes'] == job['attributes']
    assert {path.name: path.read_bytes() for path in directory.iterdir() if path.is_file()} == before


def test_saved_policy_and_complete_snapshot_ignore_changed_defaults(tmp_path, capacities, monkeypatch):
    original = policy_status(tmp_path)
    saved = update_policy(tmp_path, original['policies'], original['revision'])
    snapshot = resolve_limits(data_root=tmp_path)
    # Эта переменная задаёт только первоначальную политику, не архивный бюджет.
    monkeypatch.setenv('MISSION_PLANNER_JOB_LIMITS', '[invalid')
    assert policy_status(tmp_path) == saved
    assert resolve_limits(data_root=tmp_path) == snapshot
    assert resolve_limits(snapshot, data_root=tmp_path, snapshot=True) == snapshot
    changed = copy.deepcopy(saved['policies'])
    changed['worker']['rss_bytes'] = 1024**3
    update_policy(tmp_path, changed, saved['revision'])
    assert resolve_limits(data_root=tmp_path)['rss_bytes'] == 1024**3
    assert resolve_limits(snapshot, data_root=tmp_path, snapshot=True) == snapshot


@pytest.mark.parametrize('value', ['[invalid', 'null', '[]', '[["rss_bytes", 123]]', '{"wall_time_s":true}'])
def test_bad_initial_policy_has_a_stable_error(value, monkeypatch):
    monkeypatch.setenv('MISSION_PLANNER_JOB_LIMITS', value)
    with pytest.raises(PlannerError, match='COMPUTE_BUDGET_INVALID'):
        default_limits()


@pytest.mark.parametrize('value', ['', '[invalid', 'null', '[]', '{"worker":{}}',
    '{"worker":{"rss_bytes":true,"cpu_count":1},"trainer":{"rss_bytes":10,"cpu_count":1}}'])
def test_bad_deployment_metadata_has_a_stable_error(value, monkeypatch):
    monkeypatch.setenv('MISSION_PLANNER_RESOURCE_CAPS', value)
    with pytest.raises(PlannerError, match='RESOURCE_CAPS_INVALID'):
        resource_ceilings()


@pytest.mark.parametrize('value', ['[invalid', '{}', '[]', '{"policies":[]}', '{"policies":{"worker":{},"trainer":{}}}'])
def test_bad_saved_policy_is_not_silently_reset(tmp_path, capacities, value):
    path = tmp_path / 'system/resource-policy.json'
    path.parent.mkdir()
    path.write_text(value)
    with pytest.raises(PlannerError, match='COMPUTE_BUDGET_INVALID'):
        policy_status(tmp_path)
    assert path.read_text() == value


def test_incomplete_snapshot_and_unrepresentable_budget_have_controlled_errors(tmp_path, capacities):
    with pytest.raises(PlannerError, match='COMPUTE_BUDGET_INVALID'):
        resolve_limits({'rss_bytes': 1}, data_root=tmp_path, snapshot=True)
    with pytest.raises(PlannerError, match='COMPUTE_BUDGET_INVALID'):
        validate_limits({'wall_time_s': 10**1000})


def test_orphan_cleanup_does_not_depend_on_new_default_policy(tmp_path, capacities, monkeypatch):
    from aps_app.db.schema import jobs as job_table
    from aps_app.jobs import worker
    store = ProjectStore(tmp_path)
    jobs, job = queued(store)
    claimed = jobs.claim(job_id=job['id'])
    directory = store.project_path('fixture') / 'runs' / job['id']
    (directory / 'process-claim.json').write_text('{"marker":"fixture-only"}')
    with jobs.queue.database.transaction(write=True) as connection:
        connection.execute(job_table.update().where(job_table.c.id == job['id']).values(updated_at='2000-01-01T00:00:00+00:00'))
    calls = []
    class Monitor:
        def __init__(self, process, marker, root, limits):
            assert process is None and marker == 'fixture-only' and root == directory
        def terminate(self):
            calls.append('terminate')
    monkeypatch.setattr(worker, 'ProcessMonitor', Monitor)
    monkeypatch.setenv('MISSION_PLANNER_JOB_LIMITS', '[invalid')
    assert worker.recover_orphans(jobs) == [] and calls == []
    monkeypatch.setattr(jobs.queue, 'clock', lambda: claimed['lease_expires_at'] + 1.)
    assert worker.recover_orphans(jobs) == [job['id']]
    assert calls == ['terminate'] and jobs.get(job['id'])['status'] == 'PAUSED'
    assert jobs.get(job['id'])['attributes'] == claimed['attributes']


@pytest.mark.parametrize('metadata', ['reduced', 'invalid'])
def test_worker_keeps_queued_snapshot_resumable_when_capacity_changes(tmp_path, capacities, monkeypatch, metadata):
    from aps_app.jobs import worker
    store = ProjectStore(tmp_path)
    jobs, job = queued(store)
    original_caps = json.dumps(capacities)
    capacities['worker']['rss_bytes'] = 1024**3
    monkeypatch.setenv('MISSION_PLANNER_RESOURCE_CAPS', json.dumps(capacities) if metadata == 'reduced' else '[invalid')
    monkeypatch.setattr(worker.subprocess, 'Popen', lambda *_a, **_kw: pytest.fail('Недопустимый бюджет не запускает child'))
    worker.run_worker(tmp_path, once=True, job_id=job['id'])
    paused = jobs.get(job['id'])
    assert paused['status'] == 'PAUSED' and paused['pid'] is None
    assert ('1026_RESOURCE_CAPACITY_EXCEEDED' if metadata == 'reduced' else '1028_RESOURCE_CAPS_INVALID') in paused['error']
    assert paused['attributes'] == job['attributes']
    monkeypatch.setenv('MISSION_PLANNER_RESOURCE_CAPS', original_caps)
    assert jobs.request(job['id'], 'resume')['status'] == 'QUEUED'


def test_http_resume_error_keeps_job_paused_and_returns_capacity(tmp_path, capacities, monkeypatch):
    from fastapi.testclient import TestClient
    from aps_app.adapters.web.api import create_app
    app = create_app(tmp_path, plugins=(), allow_insecure_lan=True, allowed_hosts=['testserver'])
    app.state.auth.create_user('operator', 'test-password-long-enough', 'admin', bootstrap=True)
    jobs, job = queued(app.state.store)
    jobs.request(job['id'], 'pause')
    capacities['worker']['rss_bytes'] = 1024**3
    monkeypatch.setenv('MISSION_PLANNER_RESOURCE_CAPS', json.dumps(capacities))
    with TestClient(app) as client:
        login = client.post('/api/session/login', json={'username': 'operator', 'password': 'test-password-long-enough'})
        client.headers['x-csrf-token'] = login.json()['csrf_token']
        response = client.post('/api/jobs/' + job['id'] + '/resume')
        assert response.status_code == 400 and response.json()['code'] == '1026_RESOURCE_CAPACITY_EXCEEDED'
        assert response.json()['details']['role'] == 'worker'
        assert jobs.get(job['id'])['status'] == 'PAUSED'
        monkeypatch.setenv('MISSION_PLANNER_RESOURCE_CAPS', '[invalid')
        response = client.get('/api/resources')
        assert response.status_code == 400 and response.json()['code'] == '1028_RESOURCE_CAPS_INVALID'
