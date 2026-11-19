"""HTTP использует ту же форму, MSB configure и версии проекта."""
from copy import deepcopy

from tests.app.antenna.input_form_cases import custom_network
from fastapi.testclient import TestClient

from aps_app.adapters.web.api import create_app


def test_http_empty_project_save_reopen_new_version_and_failed_save(tmp_path):
    app = create_app(tmp_path, allow_insecure_lan=True, allowed_hosts=['testserver'])
    app.state.auth.create_user('operator', 'input-form-test-password', 'planner', bootstrap=True)
    with TestClient(app) as client:
        login = client.post('/api/session/login', json={'username': 'operator', 'password': 'input-form-test-password'})
        client.headers['x-csrf-token'] = login.json()['csrf_token']
        assert client.post('/api/projects', json={'id': 'from-empty'}).status_code == 200
        route = '/api/projects/from-empty'
        version = client.get(route).json()['fingerprint']
        entity = custom_network(client.get('/api/catalogue').json())
        response = client.post(route+'/operations/configure', json={'fingerprint': version, 'attributes': {'entity': entity}})
        assert response.status_code == 200, response.text
        saved = response.json()['result']
        version = response.json()['fingerprint']
        assert saved['scenario']['config']['stations'][0]['station_id'] == 'my-station'
        assert client.get(route).json()['project']['items'][saved['name']] == saved
        invalid = deepcopy(saved)
        invalid['name'] = 'missing-epoch'
        invalid['scenario'].pop('epoch_utc')
        rejected = client.post(route+'/operations/configure', json={'fingerprint': version, 'attributes': {'entity': invalid}})
        assert rejected.status_code == 400 and rejected.json()['code'] == 'INPUT_FORM_VALUE_INVALID'
        assert 'Начало сеанса' in rejected.json()['message']
        assert client.get(route).json()['fingerprint'] == version
        modified = deepcopy(saved)
        modified['name'] = 'longer-program'
        modified['scenario']['horizon_s'] = 240.
        response = client.post(route+'/operations/configure', json={'fingerprint': version, 'attributes': {'entity': modified}})
        assert response.status_code == 200, response.text
        reopened = client.get(route).json()['project']['items']
        assert reopened[saved['name']]['scenario']['horizon_s'] == 180.
        assert reopened['longer-program']['scenario']['horizon_s'] == 240.


def test_authenticated_physical_inputs_keep_one_program_and_prepare_adapter_fields(tmp_path):
    from tests.app.spacecraft.input_form_cases import physical_inputs
    body, ground, _, _ = physical_inputs()
    app = create_app(tmp_path, allow_insecure_lan=True, allowed_hosts=['testserver'])
    app.state.auth.create_user('operator', 'physical-form-test-password', 'planner', bootstrap=True)
    with TestClient(app) as client:
        login = client.post('/api/session/login', json={'username':'operator','password':'physical-form-test-password'})
        client.headers['x-csrf-token'] = login.json()['csrf_token']
        assert client.post('/api/projects', json={'id':'physical'}).status_code == 200
        route = '/api/projects/physical'
        for entity in (body, ground):
            response = client.post(route+'/operations/configure', json={
                'fingerprint':client.get(route).json()['fingerprint'], 'attributes':{'entity':entity}})
            assert response.status_code == 200, response.text
            saved = response.json()['result']
            assert saved['goals']['items'] == {}
            if entity is body:
                simulation = saved['scenario']['config']['soap_payload']['simulation']
                assert simulation['interval'] == saved['scenario']['horizon_s']
                assert simulation['start_time'] == saved['scenario']['epoch_utc'].removesuffix('Z')
        assert client.get('/api/jobs').json() == []
        assert {body['name'], ground['name']} <= set(client.get(route).json()['project']['items'])
