"""One installed operation declaration is enough for MSB, queue and generic HTTP."""

import json

import pytest

from mission_planner.app.job_manager import JobManager
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import DataProduct, MissionProject
from mission_planner.errors import PlannerError
from mission_planner.integration import (
    ApplicationPlugin,
    OperationDescriptor,
    PlannerOperation,
    object_schema,
)
from mission_planner.storage.local_project_store import ProjectStore


class Double(PlannerOperation):
    OPERATION = 'laboratory__double'

    def _laboratory__double_dataproduct(self, obj, attributes):
        return self.keep(DataProduct(name='doubled', format_id='laboratory-result-1.0',
                                     data={'value': obj.data['value'] * attributes['factor']}))


CONTRACT = OperationDescriptor(id=Double.OPERATION, provider_id='laboratory', provider_version='0.1.0',
    role='analysis', input_types=(DataProduct,), result_types=(DataProduct,),
    input_formats=('laboratory-input-1.0',), result_formats=('laboratory-result-1.0',),
    parameters_schema=object_schema({'factor': {'type': 'integer', 'default': 2}}), permissions=('write',))
PLUGIN = ApplicationPlugin(name='laboratory', operations=((Double, CONTRACT),))


def setup(tmp_path, monkeypatch):
    from mission_planner.app import extensions
    monkeypatch.setattr(extensions, 'installed_plugins', lambda: (PLUGIN,))
    store = ProjectStore(tmp_path)
    project = store.create('lab')
    project.add_item(DataProduct(name='input', format_id='laboratory-input-1.0', data={'value': 3}))
    store.save(project.name, project)
    return store, project, JobManager(store, plugins=(PLUGIN,))


def test_new_namespaced_super_is_discovered_validated_and_executed_in_worker(tmp_path, monkeypatch):
    from mission_planner.app.run_controller import execute_job
    store, project, jobs = setup(tmp_path, monkeypatch)
    planner = MissionPlanner(project, plugins=(PLUGIN,))
    before = project.to_dict()
    assert planner.validate_request(Double.OPERATION, project.get_item('input'), {}) == {'factor': 2}
    assert project.to_dict() == before
    assert planner.get_catalogue()['public_operations'][Double.OPERATION]['provider_id'] == 'laboratory'
    with pytest.raises(PlannerError, match='OPERATION_PARAMETERS_INVALID'):
        jobs.enqueue(project.name, Double.OPERATION, 'input', {'extra': 1}, 'operator', project.fingerprint())
    assert jobs.list() == []
    job = jobs.enqueue(project.name, Double.OPERATION, 'input', {}, 'operator', project.fingerprint())
    assert job['attributes']['factor'] == 2
    claimed = jobs.claim(job_id=job['id'])
    execute_job(store.root, claimed['id'], claimed['token'])
    finished = jobs.get(job['id'])
    assert finished['status'] == 'COMPLETE', finished['error']
    assert store.open(project.name).get_item(finished['result_name']).data == {'value': 6}


def test_worker_refuses_modified_request_before_publishing_any_result(tmp_path, monkeypatch):
    from mission_planner.app.run_controller import execute_job
    store, project, jobs = setup(tmp_path, monkeypatch)
    job = jobs.enqueue(project.name, Double.OPERATION, 'input', {}, 'operator', project.fingerprint())
    directory = store.project_path(project.name) / 'runs' / job['id']
    request_path = directory / 'request.json'
    request = json.loads(request_path.read_text())
    request['attributes']['factor'] = 11
    request_path.write_text(json.dumps(request))
    claimed = jobs.claim(job_id=job['id'])
    execute_job(store.root, claimed['id'], claimed['token'])
    finished = jobs.get(job['id'])
    assert finished['status'] == 'FAILED' and 'JOB_INPUT_CHANGED' in finished['error']
    assert store.open(project.name).to_dict() == project.to_dict()


def test_installed_namespace_and_required_descriptors_cannot_be_bypassed():
    from dataclasses import replace
    class Unknown(PlannerOperation):
        OPERATION = 'undeclared'
    bad = ApplicationPlugin(name='laboratory', operations=((Unknown, replace(CONTRACT, id='undeclared', operation='undeclared')),))
    with pytest.raises(PlannerError, match='OPERATION_NAMESPACE_INVALID'):
        MissionPlanner(MissionProject(name='bad'), plugins=(bad,))
    hidden = ApplicationPlugin(name='laboratory', configure_planner=lambda planner: planner.register_operation(Double(planner)))
    with pytest.raises(PlannerError, match='OPERATION_DESCRIPTOR_REQUIRED'):
        MissionPlanner(MissionProject(name='hidden'), plugins=(hidden,))
    planner = MissionPlanner(MissionProject(name='manual'), plugins=())
    with pytest.raises(PlannerError, match='OPERATION_DESCRIPTOR_REQUIRED'):
        planner.register_operation(Double(planner))
    planner.register_operation(Double(planner), descriptor=CONTRACT)
    assert planner.get_catalogue()['public_operations'][Double.OPERATION]['provider_id'] == 'laboratory'


def test_http_and_cli_use_the_same_dry_run_without_creating_jobs(tmp_path, monkeypatch, capsys):
    from fastapi.testclient import TestClient

    from mission_planner.adapters.cli import main
    from mission_planner.adapters.web.api import create_app
    store, project, jobs = setup(tmp_path, monkeypatch)
    main(['--data-root', str(store.root), 'run', project.name, Double.OPERATION, 'input', '--dry-run'])
    cli = json.loads(capsys.readouterr().out)
    assert cli['valid'] and cli['attributes'] == {'factor': 2}
    assert jobs.list() == []
    app = create_app(store.root, plugins=(PLUGIN,), allow_insecure_lan=True, allowed_hosts=['testserver'])
    app.state.auth.create_user('operator', 'test-password-long-enough', 'admin', bootstrap=True)
    with TestClient(app) as client:
        login = client.post('/api/session/login', json={'username': 'operator', 'password': 'test-password-long-enough'})
        client.headers['x-csrf-token'] = login.json()['csrf_token']
        catalogue = client.get('/api/catalogue').json()
        assert Double.OPERATION in catalogue['public_operations']
        url = f'/api/projects/{project.name}/operations/{Double.OPERATION}'
        request = {'object_name': 'input', 'fingerprint': project.fingerprint(), 'attributes': {}}
        response = client.post(url, json={**request, 'dry_run': True})
        assert response.status_code == 200, response.text
        assert response.json() == cli and jobs.list() == []
        rejected = client.post(url, json={**request, 'attributes': {'unknown': 5}})
        assert rejected.status_code == 400, rejected.text
        assert rejected.json()['code'] == 'OPERATION_PARAMETERS_INVALID' and jobs.list() == []
        queued = client.post(url, json=request)
        assert queued.status_code == 200, queued.text
        assert queued.json()['job']['attributes']['factor'] == 2
