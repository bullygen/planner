"""Тот же функциональный модуль доступен в HTTPS каталоге и обычном задании MSB."""
from types import SimpleNamespace

from fastapi.testclient import TestClient

from application.test_functional_modules import PARAMETERS, solve
from mission_planner.app import extensions
from mission_planner.app.job_manager import JobManager
from mission_planner.app.run_controller import execute_job
from mission_planner.adapters.web.api import create_app
from mission_planner.integration import Module, plugin
from mission_planner.scenarios.antenna.antennaarray import demo_intent
from mission_planner.storage.local_project_store import ProjectStore


def test_installed_function_is_discovered_and_runs_through_https(tmp_path, monkeypatch):
    definition = Module('https-solver', 'L2', solve, ('antennaarray',), parameters=PARAMETERS)
    extension = plugin(definition, name='https-functions')
    monkeypatch.setattr(extensions, 'entry_points', lambda **kwargs:
        [SimpleNamespace(name='functions', value='my_module:plugin', load=lambda: extension)])
    store = ProjectStore(tmp_path)
    project = store.create('module-http')
    intent = demo_intent(scan_count=1)
    intent.scenario.profile.scheduler = definition.name
    project.add_item(intent)
    store.save(project.name, project)
    app = create_app(tmp_path, allow_insecure_lan=True, allowed_hosts=['testserver'])
    app.state.auth.create_user('operator', 'module-test-password', 'admin', bootstrap=True)
    with TestClient(app, base_url='https://testserver') as client:
        response = client.post('/api/session/login', json={'username': 'operator', 'password': 'module-test-password'})
        assert response.status_code == 200
        client.headers['x-csrf-token'] = response.json()['csrf_token']
        catalogue = client.get('/api/catalogue').json()
        engine = next(row for row in catalogue['engines'] if row['plugin_id'] == definition.name)
        assert engine['capabilities']['parameters_schema'] == PARAMETERS
        assert catalogue['operations']['schedule']['experimentintent']
        assert client.get('/static/module_selector.js').status_code == 200
        response = client.post('/api/projects/module-http/operations/schedule', json={
            'object_name': intent.name, 'fingerprint': project.fingerprint(), 'attributes': {}})
        assert response.status_code == 200, response.text
        job = response.json()['job']
        jobs = JobManager(store)
        claim = jobs.claim(job_id=job['id'])
        execute_job(store.root, job['id'], claim['token'])
        final = jobs.get(job['id'])
        assert final['status'] == 'COMPLETE', final
        result = store.open('module-http').get_item(final['result_name'])
        assert result.status == 'FEASIBLE'
        assert result.diagnostics['module']['id'] == definition.name
