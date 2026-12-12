import json
import pytest
from fastapi.testclient import TestClient
from aps_app.adapters.web.api import create_app
from aps_app.adapters.agents.ollama import check_address, load_profiles
from planner.errors import PlannerError
from .ollama_fixture import ollama_fixture


@pytest.fixture
def endpoint(tmp_path, monkeypatch):
    with ollama_fixture() as provider:
        profile = tmp_path / 'providers.json'
        profile.write_text(json.dumps({'profiles': [{'id': 'lab', 'origin': provider.origin, 'models': ['test:small', 'test:cloud']}]}))
        monkeypatch.setenv('APS_OLLAMA_PROFILES', str(profile))
        app = create_app(tmp_path / 'data', allow_insecure_lan=True, allowed_hosts=['testserver'])
        app.state.auth.create_user('owner', 'named-user-long-password', 'admin', bootstrap=True)
        with TestClient(app) as client:
            login = client.post('/api/session/login', json={'username': 'owner', 'password': 'named-user-long-password'}).json()
            client.headers['x-csrf-token'] = login['csrf_token']
            project = client.post('/api/v1/projects', json={'title': 'LAN projection'}).json()['project_id']
            yield client, '/api/v1/projects/' + project + '/agents/ollama', provider


def test_registered_lan_profile_uses_the_real_mcp_document_and_revokes_its_grant(endpoint):
    client, base, provider = endpoint
    assert client.get(base).json()['profiles'] == [{'id': 'lab', 'label': 'lab', 'origin': provider.origin}]
    inventory = client.get(base + '/lab/models').json()
    assert [row['name'] for row in inventory['models']] == ['test:small']
    assert inventory['version'] == 'protocol-fixture'
    response = client.post(base + '/lab/check', json={'model': 'test:small', 'digest': 'b' * 64})
    assert response.status_code == 200, response.text
    result = response.json()
    assert result['status'] == 'VERIFIED_TOOL_ROUNDTRIP'
    assert result['tool']['id'] == 'docs/planner/TUTORIALS.md' and len(result['tool']['sha256']) == 64
    assert result['answer'] == result['tool']['sha256'] and result['model']['digest'] == 'b' * 64
    assert len(result['calls']) == 2 and all(call['prompt_eval_count'] is None for call in result['calls'])
    assert all('Authorization' not in headers and 'Cookie' not in headers for _, headers, _ in provider.calls)
    chats = [value for path, _, value in provider.calls if path == '/api/chat']
    assert [call['function']['name'] for call in chats[0]['tools']] == ['read_document']
    assert json.loads(chats[1]['messages'][-1]['content']) == result['tool']
    grant, = client.get('/api/v1/tokens').json()
    assert grant['revoked'] and grant['scopes'] == ['read'] and grant['audience'] == 'aps-mcp-v1'


def test_unavailable_or_changed_models_do_not_get_a_synthetic_tool_pass(endpoint):
    client, base, provider = endpoint
    url, payload = base + '/lab/check', {'model': 'test:small', 'digest': 'b' * 64}
    assert client.post(url, json=payload | {'digest': 'a' * 64}).json()['code'] == '0771_OLLAMA_MODEL_CHANGED'
    assert client.post(url, json=payload | {'origin': provider.origin}).json()['code'] == '0772_OLLAMA_MODEL_INVALID'
    for mode, expected in [('cloud', '0770_OLLAMA_CLOUD_MODEL_DENIED'), ('bad_args', '0783_OLLAMA_TOOL_INVALID'),
                           ('ignore_result', '0784_OLLAMA_TOOL_RESULT_UNUSED'), ('redirect', '0779_OLLAMA_REDIRECT_DENIED')]:
        provider.mode = mode
        result = client.post(url, json=payload)
        assert result.json().get('code') == expected, result.text
    for mode in ['text', 'no_call']:
        provider.mode = mode
        assert client.post(url, json=payload).json()['status'] == 'CONSULTANT_ONLY'
    assert not any(path == '/unexpected' for path, _, _ in provider.calls)
    assert all(grant['revoked'] for grant in client.get('/api/v1/tokens').json())


def test_outside_project_cannot_initiate_a_probe(endpoint):
    client, base, provider = endpoint
    response = client.post(base.replace(base.split('/')[4], 'absent') + '/lab/check', json={'model': 'test:small', 'digest': None})
    assert response.status_code in (403, 404)
    assert not provider.calls


def test_operator_profile_requires_fixed_lan_origin(tmp_path):
    profile = tmp_path/'bad.json'
    for origin in ['https://user:secret@localhost', 'http://localhost/api', 'http://localhost?other', 'file:///a']:
        profile.write_text(json.dumps({'profiles': [{'id':'lab','origin':origin}]}))
        with pytest.raises(PlannerError, match='OLLAMA_PROFILE_INVALID'):
            load_profiles(profile)
    for address in ['8.8.8.8', '169.254.169.254', '::', 'ff02::1']:
        with pytest.raises(PlannerError, match='OLLAMA_ADDRESS_DENIED'):
            check_address(address)
