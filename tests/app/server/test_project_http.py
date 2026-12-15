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


def test_project_history_compares_only_visible_fields_and_pins_ancestors(clients):
    _, sessions = clients
    owner, editor, stranger = (sessions[name] for name in ('owner', 'editor', 'stranger'))
    created = owner.post('/api/v1/projects', json={'title': 'History'}).json()
    url = '/api/v1/projects/' + created['project_id']
    base = created['revision']
    owner.post(url + '/branches', json={'branch_id': 'observations', 'revision': base}).raise_for_status()
    owner.put(url + '/members/editor', json={'role': 'editor', 'read_paths': ['/items/receiver/data'],
                                              'write_paths': ['/items/receiver/data']}).raise_for_status()
    def publish(revision, name, value):
        return owner.post(url + '/branches/observations/configure', json={'base_revision': revision,
            'entity': {'type': 'DataProduct', 'name': name, 'format_id': 'history-test', 'data': value}}).raise_for_status().json()['revision']
    visible = publish(base, 'receiver', {'value': 25, 'note': None})
    head = publish(visible, 'private-config', {'private-value': 'calibration-file'})
    route = url + '/revisions/' + head + '/history'
    first = editor.get(route, params={'limit': 1}).raise_for_status().json()
    assert first['next_revision'] == visible and first['revisions'][0]['author_name'] == 'owner'
    newer = publish(head, 'later', {'v': 7})
    second = editor.get(url + '/revisions/' + first['next_revision'] + '/history').json()
    assert [row['id'] for row in second['revisions']] == [visible, base] and second['next_revision'] is None
    branches = editor.get(url + '/branches', params={'limit': 1}).json()
    assert branches['branches'][0]['id'] == 'main'
    work, = editor.get(url + '/branches', params={'after': branches['next_after']}).json()['branches']
    assert (work['head_revision'], work['base_revision']) == (newer, base)
    assert editor.get(url + '/compare', params={'before': visible, 'after': head}).json()['changes'] == []
    comparison = editor.get(url + '/compare', params={'before': base, 'after': head}).json()
    assert comparison['changes'] == [{'path': '/items', 'kind': 'added', 'before': None,
        'after': {'text': '{"receiver": {"data": {"note": null, "value": 25}}}', 'truncated': False}}]
    assert stranger.get(route).status_code == stranger.get(url + '/branches').status_code == 404
    other = owner.post('/api/v1/projects', json={'title':'Elsewhere'}).json()
    assert owner.get(url + '/compare', params={'before': base, 'after': other['revision']}).status_code == 404
    owner.delete(url + '/members/editor').raise_for_status()
    assert editor.get(route).status_code == editor.get(url + '/compare', params={'before': base, 'after': head}).status_code == 404


def test_project_owner_selects_accounts_and_stale_roster_edits_preserve_access(clients):
    app, sessions = clients
    app.state.auth.create_user('lead', 'bounded-http-test-password', 'planner')
    with TestClient(app) as owner:
        login = owner.post('/api/session/login', json={'username': 'lead', 'password': 'bounded-http-test-password'}).json()
        owner.headers['x-csrf-token'] = login['csrf_token']
        project = owner.post('/api/v1/projects', json={'title': 'Private experiment'}).json()['project_id']
        root = '/api/v1/projects/' + project
        assert owner.get('/api/admin/users').status_code == 403
        assert owner.get('/api/v1/projects').json()[0]['is_owner']
        first = owner.get(root + '/members').json()['users']
        assert len(first) == 1 and first[0]['username'] == 'lead'
        match, = owner.get(root + '/member-candidates', params={'search': 'EDIT'}).json()['users']
        assert set(match) == {'id', 'username', 'account_number'} and match['username'] == 'editor'
        assert match['account_number'] > 0 and match['account_number'] != first[0]['account_number']
        directory = owner.get(root + '/member-candidates').json()['users']
        assert next(row for row in directory if row['id'] == match['id']) == match
        assert owner.get(root + '/member-candidates', params={'search': '%'}).json()['users'] == []
        url = root + '/members/' + match['id']
        actor = sessions['editor']
        assert sessions['stranger'].get(root + '/member-candidates').status_code == 404
        body = {'role': 'reader', 'read_paths': ['/items/visible']}
        owner.put(url, json=body, headers={'If-None-Match': '*'}).raise_for_status()
        assert owner.put(url, json=body, headers={'If-None-Match': '*'}).status_code == 412
        assert actor.get(root + '/members').status_code == actor.get(root + '/member-candidates').status_code == 403
        assert owner.get(root + '/member-candidates', params={'search': 'editor'}).json()['users'] == []
        roster = owner.get(root + '/members').json()['users']
        assert next(row['account_number'] for row in roster if row['id'] == match['id']) == match['account_number']
        old = next(row['etag'] for row in roster if row['id'] == match['id'])
        owner.put(url, json={**body, 'role': 'operator'}, headers={'If-Match': '"' + old + '"'}).raise_for_status()
        assert owner.delete(url, headers={'If-Match': '"' + old + '"'}).status_code == 412
        assert actor.get(root + '/branches/main').json()['access']['capabilities'] == ['read', 'run']
        updated = next(row for row in owner.get(root + '/members').json()['users'] if row['id'] == match['id'])
        owner.delete(url, headers={'If-Match': '"' + updated['etag'] + '"'}).raise_for_status()
        assert actor.get(root + '/branches/main').status_code == 404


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
    assert owner.post(url + '/branches/work/configure', json=body).json()['code'] == '0221_CONFIG_PATH_FORBIDDEN'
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
    from unittest.mock import patch
    with patch('aps_app.projects.service.MissionPlanner', side_effect=AssertionError('duplicate project planner')):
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


def test_owner_deletes_project_and_withdraws_public_access(clients):
    _, sessions = clients
    owner, editor, stranger = (sessions[name] for name in ('owner', 'editor', 'stranger'))
    created = owner.post('/api/v1/projects', json={'title': 'Temporary observation'}).json()
    project, revision = created['project_id'], created['revision']
    url = '/api/v1/projects/' + project
    assert owner.put(url + '/members/editor', json={'role': 'editor'}).is_success
    assert owner.put(url + '/visibility', json={'revision': revision, 'version': 0}).is_success
    copy = stranger.post(url + '/forks', json={'revision': revision, 'title': 'Independent observation'},
                         headers={'idempotency-key': 'copy-before-delete'}).json()
    assert editor.delete(url).status_code == 403
    assert stranger.delete(url).status_code == 404
    assert owner.get(url + '/branches/main').is_success
    removed = owner.delete(url)
    assert removed.is_success, removed.text
    for client in (owner, editor, stranger):
        assert project not in {row['id'] for row in client.get('/api/v1/projects').json()}
        published = client.get('/api/v1/public-projects').json()['projects']
        assert project not in {row['id'] for row in published}
        assert client.get(url + '/branches/main').status_code == 404
        assert client.get(url + '/published/' + revision).status_code == 404
    assert owner.delete(url).is_success
    assert stranger.get('/api/v1/projects/' + copy['project_id'] + '/branches/main').is_success


def test_admin_user_lifecycle_preserves_author_and_revokes_sessions(clients):
    app, sessions = clients
    owner, editor = sessions['owner'], sessions['editor']
    identity = editor.get('/api/session').json()['user']['user_id']
    endpoint = '/api/admin/users/' + identity
    assert editor.patch(endpoint, json={'username': 'scientist'}).status_code == 403
    assert owner.patch(endpoint, json={'username': 'scientist'}, headers={'x-csrf-token': ''}).status_code == 403
    assert owner.patch(endpoint, json={'username': 'owner'}).status_code == 409
    for invalid in ['admin', 'bad name', '..', '.', None]:
        assert owner.patch(endpoint, json={'username': invalid}).status_code == 400
    assert owner.patch(endpoint, json={'new_password': 'short'}).status_code == 400
    assert owner.patch(endpoint, json={'username': 'scientist'}).is_success
    assert editor.get('/api/session').status_code == 401
    password = 'bounded-http-test-password'
    def login(value):
        response = editor.post('/api/session/login', json={'username': 'scientist', 'password': value})
        if response.is_success:
            assert response.json()['user']['user_id'] == identity
            editor.headers['x-csrf-token'] = response.json()['csrf_token']
        return response.status_code
    assert login(password) == 200
    assert owner.patch(endpoint, json={'new_password': password + '-changed'}).is_success
    assert editor.get('/api/session').status_code == 401
    assert login(password) == 401
    assert login(password + '-changed') == 200
    assert owner.delete(endpoint).is_success
    assert editor.get('/api/session').status_code == 401
    assert not owner.patch(endpoint, json={'username': 'new'}).is_success
    assert password not in owner.get('/api/admin/audit').text
    assert not app.state.auth.users()[0].get('password_hash')


def test_admin_project_overview_presence_and_forks(clients):
    app, sessions = clients
    now = app.state.auth.clock()
    app.state.auth.clock = lambda: now
    owner, editor, stranger = (sessions[name] for name in ('owner', 'editor', 'stranger'))
    endpoint = '/api/admin/overview'
    presence = '/api/session/presence'
    def overview():
        data = owner.get(endpoint).raise_for_status().json()
        return data, {user['username']: user for user in data['users']}
    assert editor.get(endpoint).status_code == 403
    data, users = overview()
    assert data['signed_in'] == 3 and users['editor']['sessions'] == 1
    assert not {'password_hash', 'token_hash', 'session_hash', 'auth_epoch'} & users['owner'].keys()
    app.state.auth.login('editor', 'bounded-http-test-password', 'another')
    created = owner.post('/api/v1/projects', json={'title': 'Shared observation'}).json()
    project, revision = created['project_id'], created['revision']
    url = '/api/v1/projects/' + project
    assert owner.put(url + '/visibility', json={'revision': revision, 'version': 0}).is_success
    assert editor.post(presence, json={'tab': 'A', 'project_id': project}).status_code == 404
    assert editor.post(presence, json={'tab': 'A', 'project_id': None}, headers={'x-csrf-token': ''}).status_code == 403
    copied = stranger.post(url + '/forks', json={'revision': revision, 'title': 'Copy'},
                           headers={'idempotency-key': 'copy-for-admin'}).raise_for_status().json()
    target = copied['project_id']
    history = '/api/admin/projects/' + target + '/history'
    assert editor.get(history).status_code == 403
    branch = '/api/v1/projects/' + target + '/branches'
    stranger.post(branch, json={'revision': copied['revision'], 'branch_id': 'work'}).raise_for_status()
    stranger.post(branch + '/work/configure', json={'base_revision': copied['revision'],
                  'entity': {'type': 'DataProduct', 'name': 'receiver', 'format_id': 'observation',
                             'data': {'secret-field': 4}}}).raise_for_status()
    for tab in ('A', 'B'):
        stranger.post(presence, json={'tab': tab, 'project_id': target}).raise_for_status()
    stranger.post(presence, json={'tab': 'A', 'project_id': None}).raise_for_status()
    data, users = overview()
    assert data['signed_in'] == 3 and users['editor']['sessions'] == 2
    assert users['stranger']['open_projects'] == [target]
    projects = {p['id']: p for p in data['projects']}
    assert projects[target]['source_project'] == project and projects[project]['source_project'] is None
    assert projects[target]['owner'] == users['stranger']['user_id']
    changes = owner.get(history).raise_for_status()
    assert 'secret-field' not in changes.text
    edit, fork = changes.json()
    assert fork['action'] == 'Создана копия проекта' and edit['action'] == 'Изменены параметры'
    assert edit['author'] == fork['author'] == users['stranger']['user_id']
    assert edit['created'] >= fork['created'] == projects[target]['created']
    assert owner.get(history + '?offset=1').json() == [fork]
    app.state.auth.clock = lambda: now + 91
    assert overview()[1]['stranger']['open_projects'] == []
    account = '/api/admin/users/' + users['stranger']['user_id']
    owner.patch(account, json={'username': 'newname'}).raise_for_status()
    assert overview()[1]['newname']['sessions'] == 0
    owner.delete(account).raise_for_status()
    assert overview()[1]['newname']['deleted'] is True
    assert owner.get(history).json() == [edit, fork]
    app.state.auth.clock = lambda: now + app.state.auth.idle_seconds - 1
    assert overview()[0]['signed_in'] == 2
    app.state.auth.clock = lambda: now + app.state.auth.idle_seconds + 1
    assert overview()[0]['signed_in'] == 1


def test_personal_branch_opens_editable_copy_without_resetting_or_granting_others(clients):
    _, sessions = clients
    owner, stranger = sessions['owner'], sessions['stranger']
    source = owner.post('/api/v1/projects', json={'title': 'Template'}).raise_for_status().json()
    base = '/api/v1/projects/' + source['project_id']
    owner.put(base + '/visibility', json={'revision': source['revision'], 'version': 0}).raise_for_status()
    copied = stranger.post(base + '/forks', json={'revision': source['revision'], 'title': 'My template'},
                           headers={'Idempotency-Key': 'copy'}).raise_for_status().json()
    root = '/api/v1/projects/' + copied['project_id']
    opened = stranger.post(root + '/personal-branch', json={})
    assert opened.is_success, opened.text
    assert opened.json()['branch_id'] == 'work'
    work = root + '/branches/work'
    assert not stranger.get(work).json()['protected']
    changed = stranger.post(work + '/configure', json={'base_revision': copied['revision'],
        'entity': {'type': 'DataProduct', 'name': 'editable', 'format_id': 'test', 'data': {'value': 8}}})
    assert changed.is_success, changed.text
    reopened = stranger.post(root + '/personal-branch', json={}).raise_for_status().json()
    assert reopened['branch_id'] == 'work' and reopened['revision'] == changed.json()['revision']
    main = stranger.get(root + '/branches/main').json()
    assert main['protected'] and main['revision'] == copied['revision']
    assert owner.post(root + '/personal-branch', json={}).status_code == 404
    stranger.put(root + '/members/owner', json={'role': 'editor'}).raise_for_status()
    assert owner.post(root + '/personal-branch', json={}).status_code == 403


def test_personal_branch_respects_existing_branch_ownership(clients):
    _, sessions = clients
    owner, editor = sessions['owner'], sessions['editor']
    project = owner.post('/api/v1/projects', json={'title': 'Shared'}).raise_for_status().json()
    root = '/api/v1/projects/' + project['project_id']
    owner.put(root + '/members/editor', json={'role': 'editor'}).raise_for_status()
    editor.post(root + '/branches', json={'revision': project['revision'], 'branch_id': 'work'}).raise_for_status()
    opened = owner.post(root + '/personal-branch', json={}).raise_for_status().json()
    assert opened['branch_id'].startswith('work-')
    assert owner.post(root + '/personal-branch', json={}).json() == opened
    assert editor.get(root + '/branches/work').json()['is_branch_owner']
    assert owner.get(root + '/branches/' + opened['branch_id']).json()['is_branch_owner']
