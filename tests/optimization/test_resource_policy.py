"""Настройки ресурсов без научных расчётов: policy, очередь, API и CPU affinity."""

import copy
import json

import pytest

from mission_planner.app.compute_budget import RuntimeBudget, resolve_limits
from mission_planner.app.resource_policy import policy_status, update_policy
from mission_planner.errors import PlannerError


@pytest.fixture
def capacity(monkeypatch):
    # Метаданные другого сервера: никаких реальных выделений этих объёмов.
    caps = {'worker': {'rss_bytes': 32 * 1024**3, 'cpu_count': 8},
            'trainer': {'rss_bytes': 64 * 1024**3, 'cpu_count': 16}}
    monkeypatch.setenv('MISSION_PLANNER_RESOURCE_CAPS', json.dumps(caps))
    monkeypatch.delenv('MISSION_PLANNER_JOB_LIMITS', raising=False)
    return caps


def test_policy_persists_allows_above_old_defaults_and_detects_stale_edit(tmp_path, capacity):
    before = policy_status(tmp_path)
    values = copy.deepcopy(before['policies'])
    values['worker'].update(rss_bytes=24 * 1024**3, cpu_count=6, wall_time_s=200000)
    after = update_policy(tmp_path, values, before['revision'])
    assert after == policy_status(tmp_path)
    assert resolve_limits(data_root=tmp_path)['rss_bytes'] == 24 * 1024**3
    with pytest.raises(PlannerError, match='REVISION_CONFLICT'):
        update_policy(tmp_path, values, before['revision'])
    values['trainer']['rss_bytes'] = 65 * 1024**3
    with pytest.raises(PlannerError, match='RESOURCE_CAPACITY_EXCEEDED'):
        update_policy(tmp_path, values, after['revision'])
    assert policy_status(tmp_path) == after


@pytest.mark.parametrize('budget_request', [{'cpu_count': 1.5}, {'cpu_count': True}, {'rss_bytes': -1},
                                      {'wall_time_s': float('inf')}, {'unknown': 1}, [], {'rss_bytes': 32 * 1024**3}])
def test_invalid_or_over_policy_requests_rejected(tmp_path, capacity, budget_request):
    with pytest.raises(PlannerError, match='COMPUTE_BUDGET_INVALID'):
        resolve_limits(budget_request, data_root=tmp_path)


def test_enqueue_captures_policy_and_resume_ignores_later_policy(tmp_path, capacity):
    from mission_planner.app.job_manager import JobManager
    from mission_planner.domain import EngineProfile, PipelineDefinition
    from mission_planner.storage.local_project_store import ProjectStore
    store = ProjectStore(tmp_path)
    project = store.create('budget')
    project.add_item(PipelineDefinition(name='input', profile=EngineProfile(name='queue'), steps={'read': {'operation': 'inspect', 'obj': None, 'get_name': {}}}))
    store.save('budget', project)
    status = policy_status(tmp_path)
    values = copy.deepcopy(status['policies'])
    values['worker']['rss_bytes'] = 1024**3
    values['trainer']['rss_bytes'] = 2 * 1024**3
    updated = update_policy(tmp_path, values, status['revision'])
    jobs = JobManager(store)
    # Только очередь: операции на этих объектах не исполняются.
    job = jobs.enqueue('budget', 'run_pipeline', 'input', {}, 'tester', project.fingerprint())
    trained = jobs.enqueue('budget', 'run_training_pipeline', 'input', {}, 'tester', project.fingerprint())
    snapshot = job['attributes']['compute_budget']
    assert snapshot['rss_bytes'] == 1024**3
    assert trained['attributes']['compute_budget']['rss_bytes'] == 2 * 1024**3
    values['worker']['rss_bytes'] = 512 * 1024**2
    update_policy(tmp_path, values, updated['revision'])
    assert jobs.get(job['id'])['attributes']['compute_budget'] == snapshot
    assert resolve_limits(snapshot, data_root=tmp_path, snapshot=True) == snapshot
    assert resolve_limits(data_root=tmp_path)['rss_bytes'] == 512 * 1024**2


def test_cpu_selection_respects_inherited_affinity_without_changing_test_process(monkeypatch):
    from mission_planner.app import job_entrypoint
    calls = []
    monkeypatch.setattr(job_entrypoint.os, 'sched_getaffinity', lambda pid: {7, 3, 5})
    monkeypatch.setattr(job_entrypoint.os, 'sched_setaffinity', lambda pid, cpus: calls.append((pid, cpus)))
    assert job_entrypoint.apply_cpu_allocation(2) == [3, 5]
    assert calls == [(0, [3, 5])]
    with pytest.raises(RuntimeError, match='больше CPU'):
        job_entrypoint.apply_cpu_allocation(4)
    assert len(calls) == 1


def test_cgroup_fallback_obeys_parent_limits_with_missing_child_controller(monkeypatch):
    from types import SimpleNamespace
    from mission_planner.app import resource_policy
    monkeypatch.delenv('MISSION_PLANNER_RESOURCE_CAPS', raising=False)
    monkeypatch.setattr(resource_policy.psutil, 'virtual_memory', lambda: SimpleNamespace(total=32 * 1024**3))
    monkeypatch.setattr(resource_policy.os, 'sched_getaffinity', lambda pid: set(range(8)))
    files = {'/proc/self/cgroup': '0::/parent/job', '/sys/fs/cgroup/parent/job/memory.max': 'max',
             '/sys/fs/cgroup/parent/memory.max': str(1024**3), '/sys/fs/cgroup/parent/cpu.max': '200000 100000'}
    def read(path, *args, **kwargs):
        if str(path) not in files: raise FileNotFoundError(str(path))
        return files[str(path)]
    monkeypatch.setattr(resource_policy.Path, 'read_text', read)
    assert resource_policy.resource_ceilings() == {
        role: {'rss_bytes': 1024**3, 'cpu_count': 2} for role in ('worker', 'trainer')}


def test_science_memory_preflight_uses_job_selection_without_allocating(tmp_path, capacity):
    from mission_planner.plugins.science.antenna.antenna_memory import require_eop_memory
    from mission_planner.ports.runtime_budget import install_budget
    budget = RuntimeBudget(tmp_path, resolve_limits({'rss_bytes': 1024**3}, data_root=tmp_path))
    install_budget(budget)
    try:
        assert require_eop_memory(6, [4] * 3, 10, {})['memory_budget_bytes'] == 1024**3
        assert require_eop_memory(6, [4] * 3, 10, {'memory_budget_bytes': 2 * 1024**3})['memory_budget_bytes'] == 1024**3
        with pytest.raises(PlannerError, match='SCIENCE_MEMORY_BUDGET'):
            require_eop_memory(6, [4] * 3, 10, {'memory_budget_bytes': 1})
    finally:
        install_budget(None)


def test_resource_http_auth_roles_csrf_revision_and_static_ui(tmp_path, capacity):
    from fastapi.testclient import TestClient
    from mission_planner.adapters.web.api import create_app
    app = create_app(tmp_path, allow_insecure_lan=True, allowed_hosts=['testserver'])
    app.state.auth.create_user('operator', 'test-password-with-length', 'admin', bootstrap=True)
    app.state.auth.create_user('planner', 'test-planner-password-long', 'planner')
    with TestClient(app) as client:
        assert client.get('/api/resources').status_code == 401
        login = client.post('/api/session/login', json={'username': 'operator', 'password': 'test-password-with-length'})
        initial = client.get('/api/resources').json()
        assert initial['ceilings'] == capacity  # Web-local cgroup 1 GiB не подменяет metadata worker.
        assert 'evaluate' in initial['heavy_operations'] and 'run_training_pipeline' in initial['training_operations']
        body = {'policies': copy.deepcopy(initial['policies']), 'revision': initial['revision']}
        body['policies']['worker']['rss_bytes'] = 1024**3
        assert client.put('/api/admin/resources', json=body).status_code == 403
        client.headers['x-csrf-token'] = login.json()['csrf_token']
        assert client.put('/api/admin/resources', json=body).status_code == 200
        assert client.put('/api/admin/resources', json=body).status_code == 409
        assert client.get('/api/resources').json()['policies']['worker']['rss_bytes'] == 1024**3
        from mission_planner.domain import EngineProfile, PipelineDefinition
        project = app.state.store.create('queued')
        project.add_item(PipelineDefinition(name='input', profile=EngineProfile(name='queue'), steps={'read': {'operation': 'inspect', 'obj': None, 'get_name': {}}}))
        app.state.store.save('queued', project)
        app.state.jobs.enqueue('queued', 'run_pipeline', 'input', {}, 'operator', project.fingerprint())
        queued = client.get('/api/jobs?project_id=queued').json()[0]
        assert queued['compute_budget']['rss_bytes'] == 1024**3
        assert 'token' not in queued and 'attributes' not in queued
        assert 'view-resources' in client.get('/').text
        assert client.get('/static/resources.js').status_code == 200
        login = client.post('/api/session/login', json={'username': 'planner', 'password': 'test-planner-password-long'})
        client.headers['x-csrf-token'] = login.json()['csrf_token']
        assert client.get('/api/resources').status_code == 200
        assert client.put('/api/admin/resources', json=body).status_code == 403
