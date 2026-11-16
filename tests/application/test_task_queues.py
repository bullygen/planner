"""Очереди неизвестного плагина: только literal объекты и записи, без обучения/физики."""

import json
import sqlite3

import pytest

from mission_planner.app.extensions import ApplicationPlugin, validate_plugins
from mission_planner.app.job_manager import JobManager
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import DataProduct, MissionProject
from mission_planner.errors import PlannerError
from mission_planner.ports.tasks import ScenarioTask
from mission_planner.storage.local_project_store import ProjectStore


class LabCopy(ScenarioTask):
    TASK = 'laboratory_copy'
    RESULT_TYPES = (DataProduct,)

    def run_dataproduct(self, obj, attributes):
        result = obj.clone()
        result.data = {'copied': True}
        return self.keep(result)


class LabTrainerCopy(LabCopy):
    TASK = 'laboratory_second_pool'
    EXECUTION_KIND = 'trainer'


class LabView(ScenarioTask):
    TASK = 'laboratory_view'
    READ_ONLY = True
    RESULT_TYPES = (dict,)

    def run_dataproduct(self, obj, attributes):
        return obj.data


PLUGIN = ApplicationPlugin(name='laboratory-pools', tasks=(LabCopy, LabTrainerCopy, LabView))


@pytest.fixture
def setup(tmp_path, monkeypatch):
    from mission_planner.app import extensions
    monkeypatch.setattr(extensions, 'installed_plugins', lambda: (PLUGIN,))
    monkeypatch.delenv('MISSION_PLANNER_JOB_LIMITS', raising=False)
    caps = {'worker': {'rss_bytes': 1024**3, 'cpu_count': 1},
            'trainer': {'rss_bytes': 4 * 1024**3, 'cpu_count': 2}}
    monkeypatch.setenv('MISSION_PLANNER_RESOURCE_CAPS', json.dumps(caps))
    store = ProjectStore(tmp_path)
    project = store.create('laboratory')
    project.add_item(DataProduct(name='input', format_id='literal-fixture-1.0', data={'value': 1}))
    store.save(project.name, project)
    return store, project, JobManager(store, plugins=(PLUGIN,))


def enqueue(setup, task, **attributes):
    _store, project, jobs = setup
    return jobs.enqueue(project.name, 'run_task', 'input', {'task': task, **attributes},
                        'operator', project.fingerprint())


def test_task_declares_pool_without_new_operations_and_freezes_it(setup):
    store, project, jobs = setup
    planner = MissionPlanner(MissionProject(name='catalogue'), plugins=(PLUGIN,))
    tasks = planner.registry.describe_tasks()
    assert tasks[LabTrainerCopy.TASK]['execution_kind'] == 'trainer'
    assert LabTrainerCopy.TASK not in planner.describe_operations()
    assert jobs.task_kinds() == {LabCopy.TASK: 'worker', LabTrainerCopy.TASK: 'trainer'}
    # Undeclared control fields used to be silently ignored. The common
    # contract now refuses them before creating either queue's job.
    for task, kind in ((LabTrainerCopy.TASK, 'worker'), (LabCopy.TASK, 'trainer')):
        with pytest.raises(PlannerError, match='OPERATION_PARAMETERS_INVALID'):
            enqueue(setup, task, execution_kind=kind)
    assert jobs.list() == []
    first = enqueue(setup, LabTrainerCopy.TASK)
    second = enqueue(setup, LabCopy.TASK)
    assert first['execution_kind'] == 'trainer' and second['execution_kind'] == 'worker'
    assert first['attributes']['compute_budget']['rss_bytes'] == 4 * 1024**3
    assert second['attributes']['compute_budget']['rss_bytes'] == 1024**3
    request = json.loads((store.project_path(project.name) / 'runs' / first['id'] / 'request.json').read_text())
    assert request['execution_kind'] == 'trainer'
    # Раньше созданная trainer задача не перехватывается CPU worker.
    assert jobs.claim(kind='worker')['id'] == second['id']
    assert jobs.claim(kind='worker') is None
    assert jobs.claim(kind='trainer')['id'] == first['id']
    assert jobs.claim(kind='trainer') is None


def test_changed_plugin_declaration_does_not_reroute_saved_job(setup, monkeypatch):
    store, _, jobs = setup
    job = enqueue(setup, LabTrainerCopy.TASK)
    jobs.request(job['id'], 'pause')
    monkeypatch.setattr(LabTrainerCopy, 'EXECUTION_KIND', 'worker')
    reopened = JobManager(store, plugins=(PLUGIN,))
    assert reopened.request(job['id'], 'resume')['attributes'] == job['attributes']
    assert reopened.claim(kind='worker', job_id=job['id']) is None
    assert reopened.claim(kind='trainer', job_id=job['id'])['execution_kind'] == 'trainer'
    new = enqueue((store, setup[1], reopened), LabTrainerCopy.TASK)
    assert new['execution_kind'] == 'worker' and new['attributes']['compute_budget']['rss_bytes'] == 1024**3


@pytest.mark.parametrize('task,code', [('missing', 'TASK_UNAVAILABLE'), ('', 'TASK_REQUIRED'),
                                    (None, 'TASK_REQUIRED'), (LabView.TASK, 'TASK_READ_ONLY')])
def test_unavailable_or_read_only_step_never_creates_job(setup, task, code):
    store, project, jobs = setup
    directory = store.project_path(project.name) / 'runs'
    before = sorted(directory.iterdir())
    with pytest.raises(PlannerError, match=code):
        enqueue(setup, task)
    assert jobs.list() == [] and sorted(directory.iterdir()) == before


@pytest.mark.parametrize('attributes', [{'EXECUTION_KIND': 'gpu'}, {'EXECUTION_KIND': None},
                                     {'READ_ONLY': 'false'}, {'TASK': ''}])
def test_invalid_task_execution_metadata_rejected(attributes):
    task = type('Broken', (LabCopy,), attributes)
    with pytest.raises(PlannerError, match='PLUGIN_TASK_INVALID'):
        validate_plugins((ApplicationPlugin(name='broken', tasks=(task,)),))


def test_old_database_keeps_original_queue_and_snapshots(tmp_path):
    store = ProjectStore(tmp_path)
    path = tmp_path / 'system/jobs.sqlite'
    path.parent.mkdir(exist_ok=True)
    # Схема ранее сохранённой поставки, до добавления явной очереди.
    with sqlite3.connect(path) as db:
        db.execute('''CREATE TABLE jobs (
            id TEXT PRIMARY KEY, project_id TEXT NOT NULL, operation TEXT NOT NULL,
            object_name TEXT NOT NULL, attributes TEXT NOT NULL, owner TEXT NOT NULL,
            status TEXT NOT NULL, requested TEXT, token TEXT, progress TEXT NOT NULL,
            error TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
            fingerprint TEXT NOT NULL, result_name TEXT, pid INTEGER)''')
        for job_id, operation in [('old_task', 'run_task'), ('old_training', 'train'), ('old_calc', 'evaluate')]:
            db.execute('INSERT INTO jobs VALUES (?,?,?,?,?,?,?,NULL,NULL,?,NULL,?,?,?,NULL,NULL)',
                (job_id, 'archived', operation, 'input', '{"compute_budget":{"rss_bytes":123},"task":"laboratory_second_pool"}',
                 'operator', 'QUEUED', '{}', '2000-01-01', '2000-01-01', 'source-fingerprint'))
    jobs = JobManager(store, plugins=(PLUGIN,))
    before = jobs.list()
    assert {job['id']: job['execution_kind'] for job in before} == {
        'old_task': 'worker', 'old_training': 'trainer', 'old_calc': 'worker'}
    assert all(job['attributes']['compute_budget'] == {'rss_bytes': 123} for job in before)
    assert JobManager(store, plugins=(PLUGIN,)).list() == before
    # Старая версия после отката всё ещё может писать свою исходную строку.
    with sqlite3.connect(path) as db:
        assert len(db.execute('PRAGMA table_info(jobs)').fetchall()) == 16
        db.execute("INSERT INTO jobs SELECT 'after_rollback', project_id, operation, object_name, attributes, owner, "
                   "status, requested, token, progress, error, created_at, updated_at, fingerprint, result_name, pid "
                   "FROM jobs WHERE id='old_calc'")
    assert JobManager(store, plugins=(PLUGIN,)).get('after_rollback')['execution_kind'] == 'worker'
    assert jobs.claim(kind='trainer')['id'] == 'old_training'
    assert jobs.get('old_task')['status'] == 'QUEUED'


def test_controller_and_supervisor_use_frozen_task_pool(setup, monkeypatch):
    from mission_planner.app import run_controller, worker
    store, project, jobs = setup
    job = enqueue(setup, LabTrainerCopy.TASK)
    claimed = jobs.claim(kind='trainer', job_id=job['id'])
    class ReachedPopen(Exception):
        pass
    def no_child(*args, **kwargs):
        assert kwargs['env']['MISSION_PLANNER_PROCESS_CPUS'] == '1'
        raise ReachedPopen()
    with monkeypatch.context() as patch:
        patch.setattr(worker.subprocess, 'Popen', no_child)
        # 4 GiB бюджет выше worker ceiling: неверный pool не дошёл бы до Popen.
        with pytest.raises(ReachedPopen):
            worker.supervise_job(store, jobs, claimed)
    # Только копирование одного literal поля; никаких tensor/model/science providers.
    run_controller.execute_job(store.root, job['id'], claimed['token'])
    final = jobs.get(job['id'])
    assert final['status'] == 'COMPLETE', final['error']
    assert store.open(project.name).get_item(final['result_name']).data == {'copied': True}
    manifest = json.loads((store.project_path(project.name) / 'runs' / job['id'] / 'manifest.json').read_text())
    assert manifest['provenance']['execution_kind'] == 'trainer'


def test_http_uses_selected_plugins_for_task_budgets(setup):
    from fastapi.testclient import TestClient

    from mission_planner.adapters.web.api import create_app
    store, project, _ = setup
    app = create_app(store.root, plugins=(PLUGIN,), allow_insecure_lan=True, allowed_hosts=['testserver'])
    app.state.auth.create_user('operator', 'test-password-long-enough', 'admin', bootstrap=True)
    with TestClient(app) as client:
        login = client.post('/api/session/login', json={'username': 'operator', 'password': 'test-password-long-enough'})
        client.headers['x-csrf-token'] = login.json()['csrf_token']
        assert client.get('/api/resources').json()['task_kinds'] == {LabCopy.TASK: 'worker', LabTrainerCopy.TASK: 'trainer'}
        response = client.post('/api/projects/laboratory/operations/run_task', json={
            'object_name': 'input', 'fingerprint': project.fingerprint(),
            'attributes': {'task': LabTrainerCopy.TASK, 'compute_budget': {'rss_bytes': 3 * 1024**3}}})
        assert response.status_code == 200, response.text
        job = response.json()['job']
        assert job['execution_kind'] == 'trainer' and job['attributes']['compute_budget']['rss_bytes'] == 3 * 1024**3
        listed = client.get('/api/jobs').json()[0]
        assert listed['execution_kind'] == 'trainer' and 'token' not in listed
        assert app.state.jobs.claim(kind='worker') is None
        assert app.state.jobs.claim(kind='trainer')['id'] == job['id']


@pytest.mark.parametrize('entrypoint', ['cli', 'scenario'])
def test_waiting_helpers_dispatch_by_saved_kind(setup, monkeypatch, entrypoint, capsys):
    from mission_planner.adapters import cli
    from mission_planner.app import scenario_runner, worker
    store, project, jobs = setup
    calls = []
    def finish(data_root, *, kind, once, job_id):
        calls.append(kind)
        assert kind == 'trainer' and once and data_root == store.root
        claimed = jobs.claim(kind=kind, job_id=job_id)
        jobs.update(job_id, claimed['token'], status='COMPLETE', result_name='input')
    if entrypoint == 'cli':
        path = store.root / 'arguments.json'
        path.write_text(json.dumps({'task': LabTrainerCopy.TASK}))
        monkeypatch.setattr(worker, 'run_worker', finish)
        cli.main(['--data-root', str(store.root), 'run', project.name, 'run_task', 'input', '--attributes', str(path), '--wait'])
        assert json.loads(capsys.readouterr().out)['execution_kind'] == 'trainer'
    else:
        monkeypatch.setattr(scenario_runner, 'run_worker', finish)
        result, _ = scenario_runner.execute_operation(store, project.name, 'run_task', 'input', {'task': LabTrainerCopy.TASK})
        assert result.name == 'input'
    assert calls == ['trainer']
