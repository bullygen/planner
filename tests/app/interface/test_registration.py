"""Public registration gives the user a session and access to their own projects."""

import pytest
from fastapi.testclient import TestClient
from planner.errors import PlannerError

from aps_app.adapters.web.api import create_app

CREDENTIALS = {'username': 'radio-operator', 'password': 'fixture-password-123'}


def test_old_environment_and_existing_password_accounts(tmp_path, monkeypatch):
    monkeypatch.setenv('MISSION_PLANNER_AUTH_MODE', 'none')
    app = create_app(tmp_path, plugins=(), allow_insecure_lan=True, allowed_hosts=['testserver'])
    with TestClient(app) as browser:
        assert browser.get('/api/session').status_code == 401
        assert browser.get('/api/v1/projects').status_code == 401
        app.state.auth.create_user('existing', CREDENTIALS['password'], 'planner')
        login = browser.post('/api/session/login', json={**CREDENTIALS, 'username':'existing'})
        assert login.status_code == 200 and login.json()['user']['role'] == 'planner'


def test_registration_session_acl_and_login(tmp_path):
    app = create_app(tmp_path, plugins=(), allow_insecure_lan=True, allowed_hosts=['testserver'])
    with TestClient(app) as browser:
        assert browser.post('/api/session/register', json={**CREDENTIALS, 'role':'admin'}).status_code == 400
        assert browser.post('/api/session/register', json=CREDENTIALS, headers={'Origin':'https://elsewhere.test'}).status_code == 403
        assert browser.post('/api/session/register', json={**CREDENTIALS, 'password':'short'}).status_code == 400
        response = browser.post('/api/session/register', json=CREDENTIALS)
        assert response.status_code == 201 and 'httponly' in response.headers['set-cookie'].lower()
        session = browser.get('/api/session').json()
        assert session['user']['role'] == 'member'
        assert session['user'] == response.json()['user']
        assert browser.get('/api/admin/users').status_code == 403
        assert browser.get('/api/projects').status_code == 403
        assert browser.get('/api/jobs').status_code == 403
        assert browser.post('/api/v1/projects', json={'title':'Тест'}).status_code == 403
        browser.headers['x-csrf-token'] = session['csrf_token']
        project = browser.post('/api/v1/projects', json={'title':'Тест'}).json()['project_id']
        assert browser.post('/api/session/logout', json={}).status_code == 200
        assert browser.get('/api/session').status_code == 401
        assert browser.post('/api/session/register', json=CREDENTIALS).status_code == 409
        assert browser.post('/api/session/login', json=CREDENTIALS).json()['user'] == session['user']
        assert [p['id'] for p in browser.get('/api/v1/projects').json()] == [project]
        with TestClient(app) as other:
            account = other.post('/api/session/register', json={**CREDENTIALS, 'username':'colleague'})
            assert account.status_code == 201
            assert other.get('/api/v1/projects').json() == []
            assert other.get('/api/v1/projects/' + project + '/branches/main').status_code == 404
        app.state.auth.create_user('admin', CREDENTIALS['password'], 'admin', bootstrap=True)


def test_default_still_requires_password_and_invalid_mode_has_no_side_effect(tmp_path, monkeypatch):
    monkeypatch.delenv('MISSION_PLANNER_AUTH_MODE', raising=False)
    app = create_app(tmp_path / 'default', plugins=(), allow_insecure_lan=True, allowed_hosts=['testserver'])
    with TestClient(app) as browser:
        assert browser.get('/api/session').status_code == 401
    with pytest.raises(PlannerError, match='AUTH_MODE_INVALID'):
        create_app(tmp_path / 'invalid', plugins=(), authentication_mode='typo')
    assert not (tmp_path / 'invalid').exists()
