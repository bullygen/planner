"""Состав и связи сохраняются общей HTTP-операцией и читаются без очереди."""
from copy import deepcopy

from tests.fixtures.composition_cases import combined_system
from fastapi.testclient import TestClient

from aps_app.adapters.web.api import create_app
from planner.plugins.experiment.experiment_system import system_product


def test_system_form_semantics_versions_and_readonly_api(tmp_path):
    app = create_app(tmp_path, allow_insecure_lan=True, allowed_hosts=['testserver'])
    app.state.auth.create_user('operator', 'system-test-password', 'planner')
    with TestClient(app) as client:
        login = client.post('/api/session/login', json={'username':'operator','password':'system-test-password'})
        client.headers['x-csrf-token'] = login.json()['csrf_token']
        assert client.post('/api/projects', json={'id':'system'}).status_code == 200
        root = '/api/projects/system'
        version = client.get(root).json()['fingerprint']
        catalogue = client.get('/api/catalogue').json()
        assert 'experiment_system' in catalogue['input_forms']
        assert catalogue['public_operations']['inspect_experiment_system']['side_effect_class'] == 'read'
        entity = system_product('combined', combined_system()).to_dict()
        entity['provenance']['input_form'] = 'experiment_system'
        response = client.post(root+'/operations/configure', json={'fingerprint':version,'attributes':{'entity':entity}})
        assert response.status_code == 200, response.text
        version = response.json()['fingerprint']
        endpoint = root+'/objects/combined/tasks/inspect_experiment_system'
        report = client.get(endpoint)
        assert report.status_code == 200, report.text
        assert report.json()['usage']['ground']['receptions'] == ['send-a']
        assert not report.json()['execution_checked']
        assert client.get('/api/jobs').json() == []
        invalid = deepcopy(entity)
        invalid['name'] = 'bad-mount'
        invalid['data']['mounts'][0]['quaternion_wxyz'] = [2.,0.,0.,0.]
        rejected = client.post(root+'/operations/configure', json={'fingerprint':version,'attributes':{'entity':invalid}})
        assert rejected.status_code == 400 and rejected.json()['code'] == '0428_EXPERIMENT_SYSTEM_INVALID'
        assert client.get(root).json()['fingerprint'] == version
        changed = deepcopy(entity)
        changed['name'] = 'shared-receiver'
        changed['data']['connections'][1]['receiver_id'] = 'ground'
        saved = client.post(root+'/operations/configure', json={'fingerprint':version,'attributes':{'entity':changed}})
        assert saved.status_code == 200, saved.text
        assert client.get(root+'/objects/shared-receiver/tasks/inspect_experiment_system').json()['usage']['ground']['receptions'] == ['send-a','send-b']
        assert client.get(endpoint).json()['usage']['ground']['receptions'] == ['send-a']
