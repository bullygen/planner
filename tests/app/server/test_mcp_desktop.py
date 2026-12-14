"""One Desktop connection serves independent chats without a shared current project."""

import json

import pytest
from aps_app.adapters.web.api import create_app
from fastapi.testclient import TestClient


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
    return client.post('/api/v1/tokens/desktop', json={'scopes': ['read', *scopes]}).raise_for_status().json()


def rpc(client, key, name=None, *, url='/mcp/desktop/', **arguments):
    return client.post(url, json={'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call' if name else 'tools/list',
        'params': {'name': name, 'arguments': arguments} if name else {}},
        headers={'Authorization': 'Bearer ' + key['token'], 'Cookie': '',
                 'Accept': 'application/json, text/event-stream', 'MCP-Protocol-Version': '2025-11-25'})


def call(client, key, name, **arguments):
    result = rpc(client, key, name, **arguments).raise_for_status().json()['result']
    assert not result.get('isError'), result
    return result['structuredContent']


def test_desktop_contract_and_separate_audience(desktop):
    _, client = desktop
    assert client.post('/mcp/desktop/', json={}).status_code == 401
    key = issue(client)
    assert call(client, key, 'list_projects')['projects'] == []
    first = client.post('/api/v1/projects', json={'title': 'First'}).json()['project_id']
    project = client.post('/api/v1/tokens', json={'project_id': first, 'scopes': ['read'], 'audience': 'aps-mcp-v1'}).json()
    assert rpc(client, key, url='/mcp/').status_code == rpc(client, project).status_code == 401
    original = {t['name'] for t in rpc(client, project, url='/mcp/').json()['result']['tools']}
    tools = {t['name']: t['inputSchema'] for t in rpc(client, key).json()['result']['tools']}
    assert tools.keys() == original | {'list_projects'}
    assert all('project_id' in tools[name]['required'] for name in original)
    assert 'project_id' not in tools['list_projects']['properties']
    assert rpc(client, key, 'inspect_project').json()['result']['isError']
    assert client.delete('/api/v1/tokens/' + key['id']).is_success
    assert rpc(client, key).status_code == 401


def test_two_chats_choose_projects_per_call_and_cannot_elevate(desktop):
    _, client = desktop
    key = issue(client, 'fork')
    a, b = [client.post('/api/v1/projects', json={'title': title}).json() for title in ('Первый', 'Второй')]
    page = call(client, key, 'list_projects', limit=1)
    assert page['next_offset'] == 1
    rest = call(client, key, 'list_projects', limit=1, offset=1)
    assert {p['project_id'] for p in page['projects'] + rest['projects']} == {a['project_id'], b['project_id']}
    assert call(client, key, 'list_projects', search='Второй')['projects'][0]['project_id'] == b['project_id']
    for project in (a, b, a):
        guide = call(client, key, 'operator_guide', project_id=project['project_id'])
        assert guide['project_id'] == project['project_id'] and guide['revision'] == project['revision']
        assert set(guide['access']['capabilities']) == {'read', 'fork'}
    args = dict(project_id=a['project_id'], branch_id='study', revision=a['revision'], request_key='branch')
    denied = rpc(client, issue(client), 'fork_project', **args).json()['result']
    assert denied['isError'] and 'TOKEN_SCOPE' in str(denied)
    call(client, key, 'fork_project', **args)
    assert 'study' in str(call(client, key, 'list_project_branches', project_id=a['project_id']))
    assert 'study' not in str(call(client, key, 'list_project_branches', project_id=b['project_id']))


def test_invitation_downgrade_and_removal_apply_immediately(desktop):
    state, client = desktop
    project = client.post('/api/v1/projects', json={'title': 'Private'}).json()
    pid = project['project_id']
    owner, guest = (state.auth.resolve_user(n)['user_id'] for n in ('anna', 'ivan'))
    login(client, 'ivan')
    key = issue(client, 'edit', 'fork')
    assert call(client, key, 'list_projects')['projects'] == []
    assert rpc(client, key, 'inspect_project', project_id=pid).json()['result']['isError']
    state.project_service.set_member(pid, owner, guest, role='editor')
    assert 'edit' in call(client, key, 'operator_guide', project_id=pid)['tools']
    state.project_service.set_member(pid, owner, guest, role='reader', read_paths=['/items/a'], write_paths=[])
    guide = call(client, key, 'operator_guide', project_id=pid)
    assert set(guide['tools']) == {'read'} and guide['access']['read_paths'] == ['/items/a']
    assert rpc(client, key, 'fork_project', project_id=pid, branch_id='work',
               revision=project['revision'], request_key='no').json()['result']['isError']
    state.project_service.remove_member(pid, owner, guest)
    assert 'Private' not in json.dumps(call(client, key, 'list_projects'))
    assert rpc(client, key, 'inspect_project', project_id=pid).json()['result']['isError']
