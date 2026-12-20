"""Credential lifecycle and concurrent account management on both SQL backends."""

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from aps_app.adapters.auth.auth import AuthStore
from aps_app.db.schema import accounts, auth_sessions, auth_tokens
from aps_app.projects.service import ProjectService
from sqlalchemy import select

from planner.errors import PlannerError
from planner.storage.local_project_store import ProjectStore

PASSWORD = 'account-contract-test-password'


@pytest.fixture
def auth(database, tmp_path):
    clock = [time.time()]
    result = AuthStore(tmp_path / 'data', database=database, clock=lambda: clock[0])
    return result, clock


def member_context(auth):
    store, _ = auth
    identity = store.create_user('owner', PASSWORD, 'admin', bootstrap=True)
    login = store.login('owner', PASSWORD, 'test-address')
    principal = store.authenticate(login['token'])
    service = ProjectService(store.database, ProjectStore(store.root.parent), plugins=())
    project = service.create(identity)['project_id']
    return identity, login, principal, service, project


def test_identity_session_and_key_survive_reopening_but_not_key_replacement(auth):
    store, _ = auth
    identity, login, _, _, _ = member_context(auth)
    other = AuthStore(store.root.parent, database=store.database)
    assert other.authenticate(login['token'])['user_id'] == identity
    assert other.resolve_user('owner')['user_id'] == identity
    with pytest.raises(PlannerError, match='AUTH_KEY_MISMATCH'):
        AuthStore(store.root.parent, database=store.database, key=b'wrong-key' * 8)
    with pytest.raises(PlannerError, match='CSRF_INVALID'):
        other.authenticate(login['token'], mutation=True, csrf_token='не-токен')
    assert other.authenticate(login['token'], mutation=True, csrf_token=login['csrf_token'])['user_id'] == identity


def test_bootstrap_and_last_admin_are_serialized_across_connections(auth):
    store, _ = auth
    def bootstrap(name):
        try:
            return store.create_user(name, PASSWORD, 'admin', bootstrap=True)
        except PlannerError as error:
            return error.code
    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(bootstrap, ('first', 'second')))
    assert outcomes.count('0163_BOOTSTRAP_CLOSED') == 1
    winner = store.users()[0]['username']
    other = 'first' if winner == 'second' else 'second'
    store.create_user(other, PASSWORD, 'admin')
    def demote(name):
        try:
            store.set_access(name, 'viewer', True, 'local-operator')
            return 'changed'
        except PlannerError as error:
            return error.code
    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(demote, ('first', 'second')))
    assert sorted(outcomes) == ['0572_LAST_ADMIN', 'changed']
    assert sum(row['role'] == 'admin' and row['active'] for row in store.users()) == 1


def test_token_expiry_audience_revocation_and_no_plaintext_in_storage(auth):
    store, clock = auth
    identity, login, principal, _service, project = member_context(auth)
    issued = store.issue_token(principal, project_id=project, scopes=['read', 'run'], ttl_seconds=60, agent_id='test-agent')
    observed = store.authenticate_token(issued['token'], audience='aps-api-v1')
    assert observed['user_id'] == identity and observed['role'] == 'viewer'
    assert observed['credential_id'] == issued['id'] and observed['agent_id'] == 'test-agent'
    with pytest.raises(PlannerError, match='TOKEN_AUDIENCE'):
        store.authenticate_token(issued['token'], audience='aps-mcp-v2')
    with pytest.raises(PlannerError, match='AUTH_REQUIRED'):
        store.authenticate(issued['token'])
    with pytest.raises(PlannerError, match='AUTH_REQUIRED'):
        store.authenticate_token(login['token'], audience='aps-api-v1')
    with store.database.transaction() as connection:
        stored = [dict(row) for row in connection.execute(select(auth_tokens)).mappings()]
        sessions = [dict(row) for row in connection.execute(select(auth_sessions)).mappings()]
    assert issued['token'] not in json.dumps(stored) and login['token'] not in json.dumps(sessions)
    assert PASSWORD not in json.dumps(store.audit_events())
    assert all('token_hash' not in item for item in store.tokens(identity))
    clock[0] += 61
    with pytest.raises(PlannerError, match='AUTH_REQUIRED'):
        store.authenticate_token(issued['token'], audience='aps-api-v1')
    replacement = store.issue_token(principal, project_id=project, scopes=['read'])
    with pytest.raises(PlannerError, match='TOKEN_NOT_FOUND'):
        store.revoke_token('another-user', replacement['id'])
    store.revoke_token(identity, replacement['id'])
    with pytest.raises(PlannerError, match='AUTH_REQUIRED'):
        store.authenticate_token(replacement['token'], audience='aps-api-v1')


def test_password_access_and_deletion_revoke_all_credentials_keep_attribution(auth):
    store, _ = auth
    identity, login, principal, service, project = member_context(auth)
    store.create_user('second-admin', PASSWORD, 'admin')
    issued = store.issue_token(principal, project_id=project, scopes=['read'])
    source = service.read(project, 'main', identity)
    store.change_password('owner', PASSWORD + '-new', 'second-admin')
    for call in (lambda: store.authenticate(login['token']),
                 lambda: store.authenticate_token(issued['token'], audience='aps-api-v1'),
                 lambda: store.issue_token(principal, project_id=project, scopes=['read'])):
        with pytest.raises(PlannerError, match='AUTH_REQUIRED'):
            call()
    fresh = store.login('owner', PASSWORD + '-new', 'test-address')
    store.delete_user('owner', 'second-admin')
    with pytest.raises(PlannerError, match='AUTH_REQUIRED'):
        store.authenticate(fresh['token'])
    with pytest.raises(PlannerError, match='USER_EXISTS'):
        store.create_user('owner', PASSWORD, 'admin')
    assert store.resolve_user('owner', active_only=False)['user_id'] == identity
    assert service.read(project, 'main', identity)['project'] == source['project']
    with store.database.transaction() as connection:
        assert connection.execute(select(accounts.c.deleted).where(accounts.c.id == identity)).scalar_one() == 1
    with pytest.raises(PlannerError, match='LAST_ADMIN'):
        store.delete_user('second-admin', 'local-operator')


def test_token_scopes_cannot_exceed_current_project_membership(auth):
    store, _ = auth
    owner, _, _, service, project = member_context(auth)
    editor = store.create_user('editor', PASSWORD, 'viewer')
    service.set_member(project, owner, editor, role='editor')
    principal = store.authenticate(store.login('editor', PASSWORD, 'editor-address')['token'])
    with pytest.raises(PlannerError, match='PROJECT_FORBIDDEN'):
        store.issue_token(principal, project_id=project, scopes=['read', 'run'])
    with pytest.raises(PlannerError, match='TOKEN_POLICY_INVALID'):
        store.issue_token(principal, project_id=project, scopes=['read', 'members'])
    issued = store.issue_token(principal, project_id=project, scopes=['read', 'edit'])
    service.remove_member(project, owner, editor)
    with pytest.raises(PlannerError, match='AUTH_REQUIRED'):
        store.authenticate_token(issued['token'], audience='aps-api-v1')
    service.set_member(project, owner, editor, role='editor')
    with pytest.raises(PlannerError, match='AUTH_REQUIRED'):
        store.authenticate_token(issued['token'], audience='aps-api-v1')


def test_login_rechecks_epoch_after_slow_password_verification(auth, monkeypatch):
    from argon2 import PasswordHasher
    store, _ = auth
    store.create_user('owner', PASSWORD, 'admin')
    original = PasswordHasher.verify
    def verify(hasher, encoded, password):
        answer = original(hasher, encoded, password)
        store.change_password('owner', PASSWORD + '-replaced', 'local-operator')
        return answer
    monkeypatch.setattr(PasswordHasher, 'verify', verify)
    with pytest.raises(PlannerError, match='LOGIN_INVALID'):
        store.login('owner', PASSWORD, 'test-address')
    with store.database.transaction() as connection:
        assert connection.execute(select(auth_sessions)).first() is None


def test_backoff_and_session_expiry_use_durable_state(auth):
    store, clock = auth
    for _ in range(3):
        with pytest.raises(PlannerError, match='LOGIN_INVALID'):
            store.login('missing', 'wrong', 'test-address')
    with pytest.raises(PlannerError, match='LOGIN_THROTTLED'):
        store.login('missing', 'wrong', 'test-address')
    clock[0] += 301
    store.create_user('owner', PASSWORD, 'admin')
    login = store.login('owner', PASSWORD, 'test-address')
    clock[0] += store.idle_seconds + 1
    with pytest.raises(PlannerError, match='AUTH_REQUIRED'):
        store.authenticate(login['token'])


def test_concurrent_issue_and_membership_revoke_never_leave_a_live_token(auth):
    store, _ = auth
    owner, _, _, service, project = member_context(auth)
    operator = store.create_user('operator', PASSWORD, 'viewer')
    principal = store.authenticate(store.login('operator', PASSWORD, 'operator-address')['token'])
    for _ in range(3):
        service.set_member(project, owner, operator, role='operator')
        barrier = threading.Barrier(2)
        def issue(barrier=barrier):
            barrier.wait(timeout=5)
            try:
                return store.issue_token(principal, project_id=project, scopes=['read', 'run'])
            except PlannerError as error:
                assert error.code == '0942_PROJECT_FORBIDDEN'
                return None
        def revoke(barrier=barrier):
            barrier.wait(timeout=5)
            service.remove_member(project, owner, operator)
        with ThreadPoolExecutor(max_workers=2) as pool:
            issuing, revoking = pool.submit(issue), pool.submit(revoke)
            issued = issuing.result(timeout=10)
            revoking.result(timeout=10)
        if issued is not None:
            with pytest.raises(PlannerError, match='AUTH_REQUIRED'):
                store.authenticate_token(issued['token'], audience='aps-api-v1')


def test_bootstrap_cli_and_api_share_mounted_key(database, tmp_path, monkeypatch, capsys):
    from aps_app.adapters.cli import main
    from aps_app.adapters.web.api import create_app
    from aps_app.adapters.auth import auth as auth_module
    from fastapi.testclient import TestClient

    root = tmp_path / 'configured-data'
    system = root / 'system'
    system.mkdir(parents=True)
    unused = b'unused-local-key' * 4
    (system / 'session.key').write_bytes(unused)
    secret, password = tmp_path / 'mounted-key', tmp_path / 'bootstrap-password'
    secret.write_bytes(b'configured-shared-key' * 4)
    password.write_text(PASSWORD)
    monkeypatch.setattr(auth_module, 'SESSION_KEY_SECRET', secret)
    monkeypatch.setenv('APS_DATABASE_URL', database.engine.url.render_as_string(hide_password=False))
    monkeypatch.setenv('MISSION_PLANNER_DATA', str(root))
    main(['--data-root', str(root), 'bootstrap-admin', '--username', 'bootstrap', '--password-file', str(password)])
    assert PASSWORD not in capsys.readouterr().out
    app = create_app(root, plugins=(), allow_insecure_lan=True, allowed_hosts=['testserver'])
    with TestClient(app) as client:
        login = client.post('/api/session/login', json={'username': 'bootstrap', 'password': PASSWORD})
        assert login.status_code == 200, login.text
    assert app.state.auth.key == secret.read_bytes()
    assert (system / 'session.key').read_bytes() == unused


def test_container_bootstrap_after_registration_is_safe_to_repeat(auth, monkeypatch, tmp_path):
    from aps_app.adapters.auth.auth import server_auth

    store, _ = auth
    store.register('physicist', PASSWORD, 'first')
    secret = tmp_path / 'bootstrap'
    secret.write_text(PASSWORD + '\n')
    secret.chmod(0o600)
    monkeypatch.setenv('APS_BOOTSTRAP_ADMIN_FILE', str(secret))
    def startup(_):
        return server_auth(store.root.parent, auth_store=store)
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(startup, range(2)))
    assert store.login('admin', PASSWORD, 'second')['user']['role'] == 'admin'
    store.change_password('admin', PASSWORD + '-changed', 'admin')
    startup(None)
    assert store.login('admin', PASSWORD + '-changed', 'third')['user']['role'] == 'admin'
    assert store.resolve_user('physicist')['role'] == 'member'
    assert len(store.users()) == 2


def test_container_bootstrap_never_promotes_previous_admin_name(auth, monkeypatch, tmp_path):
    from aps_app.adapters.auth.auth import server_auth
    from sqlalchemy import update

    store, _ = auth
    former = store.create_user('former', PASSWORD, 'member')
    with store.database.transaction(write=True) as db:
        db.execute(update(accounts).where(accounts.c.id == former).values(username='admin'))
    secret = tmp_path / 'bootstrap'
    secret.write_text(PASSWORD + '-fresh')
    secret.chmod(0o600)
    monkeypatch.setenv('APS_BOOTSTRAP_ADMIN_FILE', str(secret))
    server_auth(store.root.parent, auth_store=store)
    assert store.login('admin', PASSWORD, 'first')['user']['role'] == 'member'
    assert store.login('admin-2', PASSWORD + '-fresh', 'second')['user']['role'] == 'admin'
