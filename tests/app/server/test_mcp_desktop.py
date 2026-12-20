"""One Desktop connection serves independent chats without a shared current project."""

import json

import pytest
from aps_app.adapters.web.api import create_app
from fastapi.testclient import TestClient

from .test_mcp import call, request


@pytest.fixture
def desktop(tmp_path):
    app = create_app(tmp_path, allow_insecure_lan=True, allowed_hosts=['testserver'])
    with TestClient(app) as client:
        for name in ('anna', 'ivan'):
            app.state.auth.create_user(name, 'mcp-fixture-long-password', 'member')
        login(client, 'anna')
        yield app.state, client


def login(client, name):
    user = client.post('/api/session/login', json={'username': name, 'password': 'mcp-fixture-long-password'}).json()
    client.headers['x-csrf-token'] = user['csrf_token']



def issue(client, *scopes):
    return client.post('/api/v1/tokens/mcp', json={'agent_id': 'codex-desktop', 'scopes': ['read', *scopes]}).raise_for_status().json()


def test_two_chats_choose_projects_per_call_and_cannot_elevate(desktop):
    _, client = desktop
    key = issue(client, 'fork')
    a, b = [client.post('/api/v1/projects', json={'title': title}).json() for title in ('Первый', 'Второй')]
    page = call(client, key, 'search.projects', limit=1)
    assert page['next_offset'] == 1
    rest = call(client, key, 'search.projects', limit=1, offset=1)
    assert {p['project_id'] for p in page['projects'] + rest['projects']} == {a['project_id'], b['project_id']}
    assert call(client, key, 'search.projects', search='Второй')['projects'][0]['project_id'] == b['project_id']
    for project in (a, b, a):
        guide = call(client, key, 'get_context.branch', project_id=project['project_id'])
        assert guide['project_id'] == project['project_id'] and guide['revision'] == project['revision']
        assert set(guide['access']['capabilities']) == {'read', 'fork'}
    args = dict(project_id=a['project_id'], branch_id='study', revision=a['revision'], request_key='branch')
    denied = request(client, issue(client), 'write.branch', **args)
    assert denied['isError'] and 'TOKEN_SCOPE' in str(denied)
    call(client, key, 'write.branch', **args)
    assert 'study' in str(call(client, key, 'search.branches', project_id=a['project_id']))
    assert 'study' not in str(call(client, key, 'search.branches', project_id=b['project_id']))


def test_invitation_downgrade_and_removal_apply_immediately(desktop):
    state, client = desktop
    project = client.post('/api/v1/projects', json={'title': 'Private'}).json()
    pid = project['project_id']
    owner, guest = (state.auth.resolve_user(n)['user_id'] for n in ('anna', 'ivan'))
    login(client, 'ivan')
    key = issue(client, 'edit', 'fork')
    assert call(client, key, 'search.projects')['projects'] == []
    assert request(client, key, 'search.objects', project_id=pid)['isError']
    state.project_service.set_member(pid, owner, guest, role='editor')
    assert call(client, key, 'search.projects', group='invited')['projects'][0]['project_id'] == pid
    assert call(client, key, 'search.projects', group='own')['projects'] == []
    assert 'edit' in call(client, key, 'get_context.branch', project_id=pid)['access']['capabilities']
    state.project_service.set_member(pid, owner, guest, role='reader', read_paths=['/items/a'], write_paths=[])
    guide = call(client, key, 'get_context.branch', project_id=pid)
    assert set(guide['access']['capabilities']) == {'read'} and guide['access']['read_paths'] == ['/items/a']
    assert request(client, key, 'write.branch', project_id=pid, branch_id='work',
               revision=project['revision'], request_key='no')['isError']
    state.project_service.remove_member(pid, owner, guest)
    assert 'Private' not in json.dumps(call(client, key, 'search.projects'))
    assert request(client, key, 'search.objects', project_id=pid)['isError']
