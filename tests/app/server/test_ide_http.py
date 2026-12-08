"""Browser entry uses the parent session and does not accept user runtime URLs."""

from aps_app.adapters.web.api import create_app
from fastapi.testclient import TestClient


def test_secure_parent_cookie_and_no_unconfigured_host_process_fallback(tmp_path):
    app = create_app(tmp_path, allow_insecure_lan=False, allowed_hosts=['testserver'])
    app.state.auth.create_user('owner', 'hosted-ide-http-password', 'admin')
    with TestClient(app, base_url='https://testserver') as client:
        response = client.post('/api/session/login', json={'username': 'owner', 'password': 'hosted-ide-http-password'})
        assert response.status_code == 200
        cookie = client.cookies.get('__Host-planner_session')
        assert cookie and 'Secure' in response.headers['set-cookie'] and 'HttpOnly' in response.headers['set-cookie']
        assert 'session_hash' not in client.get('/api/session').text
        client.headers['x-csrf-token'] = response.json()['csrf_token']
        project = client.post('/api/v1/projects', json={}).json()
        base = '/api/v1/projects/' + project['project_id']
        client.post(base + '/branches', json={'revision': project['revision'], 'branch_id': 'work'})
        workspace = client.post(base + '/workspaces', json={'branch_id': 'work', 'revision': project['revision'], 'graph_name': ''}).json()
        endpoint = base + '/workspaces/' + workspace['id'] + '/open'
        assert client.post(endpoint, json={'url': 'http://127.0.0.1:9999'}).json()['code'] == '0511_INPUT_INVALID'
        assert client.post(endpoint, json={}).json()['code'] == '1651_WORKSPACE_LAUNCHER_NOT_CONFIGURED'
    with TestClient(app, base_url='https://testserver') as legacy:
        assert legacy.get('/api/session', headers={'Cookie': 'planner_session=' + cookie}).status_code == 401
