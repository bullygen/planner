"""Очереди неизвестного плагина: только literal объекты и записи, без обучения/физики."""

import json

import pytest

from planner.runtime.extensions import ApplicationPlugin
from aps_app.jobs.job_manager import JobManager
from planner import MissionPlanner
from planner.domain import DataProduct, MissionProject
from planner.errors import PlannerError
from planner.ports.tasks import ProjectTask
from planner.storage.local_project_store import ProjectStore
from tests.fixtures.laboratory import LabCopy


class LabTrainerCopy(LabCopy):
    TASK = 'laboratory_second_pool'
    EXECUTION_KIND = 'trainer'


class LabView(ProjectTask):
    TASK = 'laboratory_view'
    READ_ONLY = True
    RESULT_TYPES = (dict,)

    def run_dataproduct(self, obj, attributes):
        return obj.data


PLUGIN = ApplicationPlugin(name='laboratory-pools', tasks=(LabCopy, LabTrainerCopy, LabView))


@pytest.fixture
def setup(tmp_path, monkeypatch):
    from planner.runtime import extensions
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
    from planner.catalogue import installed_operations, catalogue_manifest
    registry, catalogue = installed_operations(plugins=(PLUGIN,))
    assert registry.task(LabTrainerCopy.TASK).TASK == LabTrainerCopy.TASK
    assert catalogue.describe() == jobs.catalogue.describe() == planner.operation_catalogue.describe()
    contracts = [item['contract'] for item in catalogue_manifest(planner)['operations'].values()]
    assert any(row['task'] == LabTrainerCopy.TASK and row['execution_kind'] == 'trainer' for row in contracts)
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


@pytest.mark.parametrize('task,code', [('missing', '1491_TASK_UNAVAILABLE'), ('', '1490_TASK_REQUIRED'),
                                    (None, '1490_TASK_REQUIRED'), (LabView.TASK, '1489_TASK_READ_ONLY')])
def test_unavailable_or_read_only_step_never_creates_job(setup, task, code):
    store, project, jobs = setup
    directory = store.project_path(project.name) / 'runs'
    before = sorted(directory.iterdir())
    with pytest.raises(PlannerError, match=code):
        enqueue(setup, task)
    assert jobs.list() == [] and sorted(directory.iterdir()) == before


def test_controller_and_supervisor_use_frozen_task_pool(setup, monkeypatch):
    from aps_app.jobs import run_controller, worker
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

    from aps_app.adapters.web.api import create_app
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


def test_cli_dispatches_by_saved_kind(setup, monkeypatch, capsys):
    from aps_app.adapters import cli
    from aps_app.jobs import worker
    store, project, jobs = setup
    calls = []
    def finish(data_root, *, kind, once, job_id):
        calls.append(kind)
        assert kind == 'trainer' and once and data_root == store.root
        claimed = jobs.claim(kind=kind, job_id=job_id)
        jobs.update(job_id, claimed['token'], status='COMPLETE', result_name='input')
    monkeypatch.setattr(worker, 'run_worker', finish)
    path = store.root / 'arguments.json'
    path.write_text(json.dumps({'task': LabTrainerCopy.TASK}))
    cli.main(['--data-root', str(store.root), 'run', project.name, 'run_task', 'input', '--attributes', str(path), '--wait'])
    assert json.loads(capsys.readouterr().out)['execution_kind'] == 'trainer'
    assert calls == ['trainer']
