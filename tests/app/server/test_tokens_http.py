"""Project-scoped SDK credentials cannot inherit session or infrastructure powers."""

import json

import pytest
from aps_app.adapters.web.api import create_app
from fastapi.testclient import TestClient


@pytest.fixture
def server(tmp_path):
    app = create_app(tmp_path, allow_insecure_lan=True, allowed_hosts=['testserver'])
    users = {}
    for name, role in [('owner', 'admin'), ('specialist', 'viewer')]:
        app.state.auth.create_user(name, 'scoped-token-fixture-password', role)
        client = TestClient(app)
        login = client.post('/api/session/login', json={'username': name, 'password': 'scoped-token-fixture-password'})
        client.headers['x-csrf-token'] = login.json()['csrf_token']
        users[name] = client
    try:
        yield app, users
    finally:
        for client in users.values():
            client.close()


def create(owner):
    project = owner.post('/api/v1/projects', json={'title': 'Token test'}).json()
    return '/api/v1/projects/' + project['project_id'], project


def issue(client, project, scopes, **options):
    result = client.post('/api/v1/tokens', json={'project_id': project, 'scopes': scopes, **options})
    assert result.status_code == 200, result.text
    return result.json()


def test_token_route_scope_audience_confused_credentials_and_revocation(server):
    app, users = server
    owner = users['owner']
    url, project = create(owner)
    other_url, _ = create(owner)
    assert owner.post('/api/v1/tokens', json={'project_id': [], 'scopes': ['read']}).status_code == 400
    issued = issue(owner, project['project_id'], ['read'])
    with TestClient(app, headers={'Authorization': 'Bearer ' + issued['token']}) as remote:
        response = remote.get(url + '/branches/main')
        assert response.status_code == 200, response.text
        assert response.json()['access']['capabilities'] == ['read']
        assert response.json()['access']['write_paths'] == []
        assert remote.get(other_url + '/branches/main').status_code == 403
        for endpoint in ('/api/admin/users', '/api/projects', '/api/v1/tokens'):
            assert remote.get(endpoint).status_code == 403
        for suffix in ('/branches', '/branches/main/configure', '/branches/main/jobs'):
            assert remote.post(url + suffix, json={}).status_code == 403
        assert remote.put(url + '/members/specialist', json={'role': 'owner'}).status_code == 403
        mixed = owner.get(url + '/branches/main', headers={'Authorization': 'Bearer ' + issued['token']})
        assert mixed.status_code == 401
        assert owner.delete('/api/v1/tokens/' + issued['id']).status_code == 200
        assert remote.get(url + '/branches/main').status_code == 401
    mcp = owner.post('/api/v1/tokens/mcp', json={'project_id':project['project_id'],'scopes':['read'],'agent_id':'other'}).raise_for_status().json()
    with TestClient(app, headers={'Authorization': 'Bearer ' + mcp['token']}) as remote:
        assert remote.get(url + '/branches/main').json()['code'] == '1506_TOKEN_AUDIENCE'
    listed = owner.get('/api/v1/tokens').json()
    assert issued['token'] not in json.dumps(listed) and all('token' not in row for row in listed)


def test_scoped_token_uses_current_field_projection_membership_and_account_state(server):
    app, users = server
    owner, specialist = users['owner'], users['specialist']
    url, project = create(owner)
    assert owner.post(url + '/branches', json={'revision': project['revision'], 'branch_id': 'work'}).status_code == 200
    revision = project['revision']
    for name, value in [('visible', 7), ('closed', 'hidden scientific input')]:
        response = owner.post(url + '/branches/work/configure', json={'base_revision': revision,
            'entity': {'type': 'DataProduct', 'name': name, 'format_id': 'fixture', 'data': {'value': value}}})
        assert response.status_code == 200, response.text
        revision = response.json()['revision']
    assert owner.put(url + '/members/specialist', json={'role': 'reader', 'read_paths': ['/items/visible'],
                                                      'write_paths': []}).status_code == 200
    assert specialist.post('/api/v1/tokens', json={'project_id': project['project_id'],
                                                 'scopes': ['read', 'run']}).status_code == 403
    issued = issue(specialist, project['project_id'], ['read'])
    with TestClient(app, headers={'Authorization': 'Bearer ' + issued['token']}) as remote:
        answer = remote.get(url + '/branches/work')
        assert answer.status_code == 200
        assert set(answer.json()['project']['items']) == {'visible'}
        assert 'hidden scientific input' not in answer.text
        assert owner.delete(url + '/members/specialist').status_code == 200
        assert remote.get(url + '/branches/work').status_code == 401
        assert owner.put(url + '/members/specialist', json={'role': 'reader'}).status_code == 200
        assert remote.get(url + '/branches/work').status_code == 401
        assert owner.delete('/api/admin/users/specialist').status_code == 200
        assert remote.get(url + '/branches/work').status_code == 401
        assert specialist.get('/api/v1/tokens').status_code == 401


def test_bearer_job_runs_after_client_close_and_records_agent_identity(server):
    from aps_app.jobs.worker import run_worker

    from planner.domain import PipelineDefinition

    app, users = server
    owner = users['owner']
    url, project = create(owner)
    assert owner.post(url + '/branches', json={'revision': project['revision'], 'branch_id': 'work'}).status_code == 200
    revision = project['revision']
    data = {'type': 'DataProduct', 'name': 'input', 'format_id': 'fixture', 'data': {'value': 9}}
    graph = PipelineDefinition(name='graph', steps={
        'read': {'operation': 'inspect', 'obj': '@input', 'get': 'data'}}).to_dict()
    for entity in (data, graph):
        response = owner.post(url + '/branches/work/configure', json={'base_revision': revision, 'entity': entity})
        assert response.status_code == 200, response.text
        revision = response.json()['revision']
    issued = issue(owner, project['project_id'], ['read', 'run'], agent_id='bounded-contract-agent')
    body = {'revision': revision, 'operation': 'run_pipeline', 'object_name': 'graph',
            'attributes': {'bindings': {'input': 'input'}}}
    with TestClient(app, headers={'Authorization': 'Bearer ' + issued['token']}) as remote:
        response = remote.post(url + '/branches/work/jobs', json=body, headers={'Idempotency-Key': 'shared-request'})
        assert response.status_code == 200, response.text
        job_id = response.json()['job_id']
    repeated = owner.post(url + '/branches/work/jobs', json=body, headers={'Idempotency-Key': 'shared-request'}).json()
    assert repeated['job_id'] == job_id and repeated['reused'] is True
    run_worker(app.state.store.root, once=True, job_id=job_id)
    with TestClient(app, headers={'Authorization': 'Bearer ' + issued['token']}) as remote:
        status = remote.get(url + '/jobs/' + job_id).json()
        assert status['status'] == 'COMPLETE', status
        saved = remote.get(url + '/jobs/' + job_id + '/result').json()
    context = saved['manifest']['provenance']['experiment_revision']
    assert context['user_id'] == app.state.auth.resolve_user('owner')['user_id']
    assert context['credential_id'] == issued['id'] and context['agent_id'] == 'bounded-contract-agent'
    assert saved['result']['data']['steps']['read']['output']['value'] == {'value': 9}
    directory = app.state.store.project_path(project['project_id']) / 'runs' / job_id
    for filename in ('request.json', 'manifest.json', 'journal.json', 'worker.log'):
        assert issued['token'] not in (directory / filename).read_text()
