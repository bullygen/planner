"""Real sessions, direct HTTP and old-route bypass attempts for managed projects."""

import pytest
from aps_app.adapters.web.api import create_app
from fastapi.testclient import TestClient


@pytest.fixture
def clients(tmp_path):
    app = create_app(tmp_path, allow_insecure_lan=True, allowed_hosts=['testserver'])
    auth = app.state.auth
    for name, role in [('owner', 'admin'), ('editor', 'viewer'), ('stranger', 'admin')]:
        auth.create_user(name, 'bounded-http-test-password', role)
    sessions = {}
    try:
        for name in ('owner', 'editor', 'stranger'):
            client = TestClient(app)
            result = client.post('/api/session/login', json={'username': name, 'password': 'bounded-http-test-password'})
            client.headers['x-csrf-token'] = result.json()['csrf_token']
            sessions[name] = client
        yield app, sessions
    finally:
        for client in sessions.values():
            client.close()


def test_managed_http_revision_conflict_scope_and_legacy_bypass(clients):
    app, sessions = clients
    owner, editor, stranger = (sessions[name] for name in ('owner', 'editor', 'stranger'))
    created = owner.post('/api/v1/projects', json={'title': 'My protected project'}).json()
    project, revision = created['project_id'], created['revision']
    url = '/api/v1/projects/' + project
    assert stranger.get('/api/v1/projects').json() == []
    assert stranger.get(url + '/branches/main').status_code == 404
    assert owner.put(url + '/members/editor', json={'role': 'editor', 'read_paths': ['/items/visible'],
                                                  'write_paths': ['/items/visible']}).status_code == 200
    assert editor.post(url + '/branches', json={'revision': revision, 'branch_id': 'own'}).status_code == 200
    body = {'base_revision': revision, 'source_text': '# retain my comment',
            'entity': {'type': 'DataProduct', 'name': 'visible', 'format_id': 'test', 'data': {'value': 8}}}
    accepted = editor.post(url + '/branches/own/configure', json=body)
    assert accepted.status_code == 200, accepted.text
    head = accepted.json()['revision']
    conflict = editor.post(url + '/branches/own/configure', json=body)
    assert conflict.status_code == 409, conflict.text
    draft = editor.get(url + '/drafts/' + conflict.json()['draft_id']).json()
    assert draft['payload']['source_text'] == '# retain my comment'
    assert editor.get(url + '/branches/own').json()['revision'] == head
    assert set(editor.get(url + '/branches/own').json()['project']) == {'items'}
    assert owner.get(url + '/branches/main').json()['revision'] == revision
    denied = editor.post(url + '/branches/own/configure', json={**body, 'base_revision': head,
        'entity': {**body['entity'], 'name': 'hidden'}})
    assert denied.status_code == 403
    for client in (owner, editor, stranger):
        assert all(row['id'] != project for row in client.get('/api/projects').json())
        for suffix in ('', '/bundle', '/files', '/objects/visible', '/verify', '/constraint-coverage'):
            assert client.get('/api/projects/' + project + suffix).status_code == 403
        assert client.post('/api/projects/' + project + '/operations/configure', json={}).status_code == 403
        assert client.put('/api/projects/' + project + '/files/secret', content=b'bad').status_code == 403
    assert owner.delete(url + '/members/editor').status_code == 200
    assert editor.get(url + '/events').status_code == 404
    assert editor.get(url + '/drafts/' + conflict.json()['draft_id']).status_code == 404
    # A revoked account loses access before even reaching membership checks.
    app.state.auth.set_access('editor', 'viewer', False, 'owner')
    assert editor.get('/api/v1/projects').status_code == 401


def test_legacy_ids_csrf_and_path_guards(clients):
    _, sessions = clients
    owner = sessions['owner']
    assert owner.post('/api/projects', json={'id': 'aps_old_project'}).status_code == 200
    assert owner.get('/api/projects/aps_old_project').status_code == 200
    created = owner.post('/api/v1/projects', json={}).json()
    url = '/api/v1/projects/' + created['project_id']
    assert owner.post(url + '/branches', json={'revision': created['revision'], 'branch_id': 'work'}).status_code == 200
    body = {'base_revision': created['revision'], 'entity': {'type': 'DataProduct', 'name': 'value',
        'format_id': 'test', 'data': {'input_path': '/etc/passwd'}}}
    assert owner.post(url + '/branches/work/configure', json=body).json()['code'] == 'CONFIG_PATH_FORBIDDEN'
    owner.headers.pop('x-csrf-token')
    assert owner.post(url + '/branches', json={}).status_code == 403


def test_http_revision_queue_worker_result_and_legacy_job_protection(clients):
    from aps_app.jobs.worker import run_worker

    from planner.domain import EngineProfile, PipelineDefinition
    app, sessions = clients
    owner, stranger = sessions['owner'], sessions['stranger']
    created = owner.post('/api/v1/projects', json={}).json()
    project, revision = created['project_id'], created['revision']
    url = '/api/v1/projects/' + project
    assert owner.post(url + '/branches', json={'revision': revision, 'branch_id': 'work'}).status_code == 200
    data = {'type': 'DataProduct', 'name': 'input', 'format_id': 'test', 'data': {'value': 4}}
    graph = PipelineDefinition(name='graph', profile=EngineProfile(name='explicit'), steps={
        'read': {'operation': 'inspect', 'obj': '@input', 'get': 'data'}}).to_dict()
    for item in (data, graph):
        accepted = owner.post(url + '/branches/work/configure', json={'base_revision': revision, 'entity': item})
        assert accepted.status_code == 200, accepted.text
        revision = accepted.json()['revision']
    body = {'revision': revision, 'operation': 'run_pipeline', 'object_name': 'graph',
            'attributes': {'bindings': {'input': 'input'}}}
    headers = {'Idempotency-Key': 'browser-request'}
    submitted = owner.post(url + '/branches/work/jobs', json=body, headers=headers)
    assert submitted.status_code == 200, submitted.text
    assert owner.post(url + '/branches/work/jobs', json=body, headers=headers).json()['reused'] is True
    job = submitted.json()['job_id']
    assert stranger.get(url + '/jobs/' + job).status_code == 404
    for client in (owner, stranger):
        assert not client.get('/api/jobs').json()
        assert client.get('/api/jobs/' + job + '/artifacts/journal.json').status_code == 403
        assert client.post('/api/jobs/' + job + '/cancel').status_code == 403
    run_worker(app.state.store.root, once=True, job_id=job)
    status = owner.get(url + '/jobs/' + job).json()
    assert status['status'] == 'COMPLETE', status
    saved = owner.get(url + '/jobs/' + job + '/result').json()
    assert saved['manifest']['provenance']['experiment_revision']['revision'] == revision
    assert saved['result']['data']['steps']['read']['output']['value'] == {'value': 4}
