"""Вход без пароля: пустые проекты и HTTP, без вычислительных заданий."""

import pytest
from fastapi.testclient import TestClient

from mission_planner.adapters.web.api import create_app
from mission_planner.errors import PlannerError
from mission_planner.security.auth import AuthStore


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv('MISSION_PLANNER_AUTH_MODE', 'none')
    app = create_app(tmp_path, plugins=(), allow_insecure_lan=True, allowed_hosts=['193.232.4.137'])
    with TestClient(app, base_url='http://193.232.4.137:8080') as client:
        yield app, client


def test_no_login_no_cookie_and_project_mutations_with_csrf(client):
    app, browser = client
    response = browser.get('/api/session')
    assert response.status_code == 200 and 'set-cookie' not in response.headers
    session = response.json()
    assert session['auth_required'] is False and session['user']['role'] == 'admin'
    assert not app.state.auth.users()
    assert browser.get('/').status_code == 200
    assert browser.get('/api/projects').json() == []
    assert browser.post('/api/projects', json={'id': 'missing-csrf'}).status_code == 403
    browser.headers['x-csrf-token'] = session['csrf_token']
    assert browser.post('/api/projects', json={'id': 'saved'}).status_code == 200
    assert browser.get('/api/projects/saved').status_code == 200
    events = browser.get('/api/admin/audit').json()
    assert any(row['actor'] == 'open-access' for row in events)
    assert browser.get('/api/resources').status_code == 200
    assert browser.get('/api/jobs').json() == []


def test_open_mode_preserves_origin_host_and_csrf_boundaries(client):
    _, browser = client
    browser.headers['x-csrf-token'] = browser.get('/api/session').json()['csrf_token']
    response = browser.post('/api/projects', json={'id': 'blocked'}, headers={'Origin': 'http://elsewhere.invalid'})
    assert response.status_code == 403 and response.json()['code'] == 'ORIGIN_FORBIDDEN'
    response = browser.get('/api/projects', headers={'Host': 'elsewhere.invalid'})
    assert response.status_code == 400 and response.json()['code'] == 'HOST_FORBIDDEN'
    response = browser.post('/api/projects', json={'id': 'blocked'}, headers={'x-csrf-token': 'wrong'})
    assert response.status_code == 403 and response.json()['code'] == 'CSRF_INVALID'
    assert browser.get('/api/projects').json() == []


@pytest.mark.parametrize('method,url,body', [
    ('post', '/api/session/login', {'username': 'anything', 'password': 'anything'}),
    ('post', '/api/session/logout', {}),
    ('post', '/api/session/password', {'new_password': 'ignored-password'}),
    ('post', '/api/admin/users', {'username': 'new', 'password': 'ignored-password', 'role': 'admin'}),
    ('patch', '/api/admin/users/old', {'role': 'viewer', 'active': False}),
])
def test_password_controls_are_disabled_not_silently_applied(client, method, url, body):
    app, browser = client
    token = browser.get('/api/session').json()['csrf_token']
    response = getattr(browser, method)(url, json=body, headers={'x-csrf-token': token})
    assert response.status_code == 400 and response.json()['code'] == 'AUTH_DISABLED'
    assert not app.state.auth.users()


def test_returning_to_password_mode_keeps_existing_accounts(tmp_path):
    password = 'literal-fixture-password'
    auth = AuthStore(tmp_path)
    auth.create_user('original', password, 'admin', bootstrap=True)
    open_app = create_app(tmp_path, plugins=(), allow_insecure_lan=True,
                          allowed_hosts=['testserver'], authentication_mode='none')
    with TestClient(open_app) as browser:
        assert browser.get('/api/session').json()['auth_required'] is False
    locked = create_app(tmp_path, plugins=(), allow_insecure_lan=True,
                       allowed_hosts=['testserver'], authentication_mode='password')
    with TestClient(locked) as browser:
        assert browser.get('/api/session').status_code == 401
        assert browser.post('/api/session/login', json={'username': 'original', 'password': password}).status_code == 200
        assert browser.get('/api/session').json()['auth_required'] is True
    assert len(locked.state.auth.users()) == 1


def test_default_still_requires_password_and_invalid_mode_has_no_side_effect(tmp_path, monkeypatch):
    monkeypatch.delenv('MISSION_PLANNER_AUTH_MODE', raising=False)
    app = create_app(tmp_path / 'default', plugins=(), allow_insecure_lan=True, allowed_hosts=['testserver'])
    with TestClient(app) as browser:
        assert browser.get('/api/session').status_code == 401
    with pytest.raises(PlannerError, match='AUTH_MODE_INVALID'):
        create_app(tmp_path / 'invalid', plugins=(), authentication_mode='typo')
    assert not (tmp_path / 'invalid').exists()
