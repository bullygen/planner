"""Установленный L5 виден через HTTPS и исполняется обычной очередью trainer."""
from types import SimpleNamespace

from fastapi.testclient import TestClient

from mission_planner.adapters.web.api import create_app
from mission_planner.app import extensions
from mission_planner.app.job_manager import JobManager
from mission_planner.app.run_controller import execute_job
from mission_planner.integration import Module, plugin
from mission_planner.scenarios.antenna.antennaarray import demo_intent
from mission_planner.storage.local_project_store import ProjectStore
from training.core.test_external_modules import PARAMETERS, predict, train


def test_external_training_catalogue_and_trainer_queue(tmp_path, monkeypatch):
    module = Module('http-training', 'L5', train, ('antennaarray',), parameters=PARAMETERS, predict=predict)
    extension = plugin(module)
    monkeypatch.setattr(extensions, 'entry_points', lambda **kwargs: [
        SimpleNamespace(name='external-training', value='external_training:application_plugin', load=lambda: extension)])
    store = ProjectStore(tmp_path)
    project = store.create('external-http')
    intent = demo_intent(scan_count=1)
    intent.scenario.config['training_module'] = module.name
    project.add_item(intent)
    store.save(project.name, project)
    app = create_app(tmp_path, allow_insecure_lan=True, allowed_hosts=['testserver'])
    app.state.auth.create_user('operator', 'external-training-password', 'admin', bootstrap=True)
    with TestClient(app, base_url='https://testserver') as client:
        login = client.post('/api/session/login', json={'username': 'operator', 'password': 'external-training-password'})
        assert login.status_code == 200
        client.headers['x-csrf-token'] = login.json()['csrf_token']
        catalogue = client.get('/api/catalogue').json()
        assert catalogue['operations']['train']['experimentintent']
        spec = next(item for item in catalogue['engines'] if item['plugin_id'] == module.name)
        assert spec['kind'] == 'training' and spec['capabilities']['level'] == 'L5'
        response = client.post('/api/projects/external-http/operations/train', json={
            'object_name': intent.name, 'fingerprint': project.fingerprint(), 'attributes': {}})
        assert response.status_code == 200, response.text
        job = response.json()['job']
        jobs = JobManager(store)
        assert jobs.execution_kind('train', {}) == 'trainer'
        claim = jobs.claim(job_id=job['id'], kind='trainer')
        execute_job(store.root, job['id'], claim['token'])
        result = jobs.get(job['id'])
        assert result['status'] == 'COMPLETE', result
        model = store.open(project.name).get_item(result['result_name'])
        assert model.state == 'COMPLETE' and model.metrics['steps'] == 3
