"""Import actual legacy tables without modifying the source or scientific snapshots."""

import hashlib
import hmac
import json
import sqlite3
import time
from contextlib import closing

import pytest
from aps_app.adapters.auth.auth import AuthStore
from aps_app.adapters.auth.migration import migrate_legacy
from aps_app.db.schema import accounts, revisions
from aps_app.projects.service import ProjectService
from argon2 import PasswordHasher, Type
from sqlalchemy import select

from planner.errors import PlannerError
from planner.storage.local_project_store import ProjectStore


@pytest.fixture
def legacy(tmp_path, database):
    root = tmp_path / 'data'
    system = root / 'system'
    system.mkdir(parents=True)
    key, token, password = b'legacy-fixture-key' * 4, 'legacy-session-token', 'legacy-fixture-password'
    (system / 'session.key').write_bytes(key)
    hashed = PasswordHasher(type=Type.ID).hash(password)
    path = system / 'auth.sqlite'
    now = time.time()
    with closing(sqlite3.connect(path)) as connection:
        connection.executescript('''
            CREATE TABLE users (username TEXT PRIMARY KEY, password_hash TEXT NOT NULL, role TEXT NOT NULL,
                active INTEGER NOT NULL DEFAULT 1, created REAL NOT NULL);
            CREATE TABLE sessions (token_hash TEXT PRIMARY KEY, username TEXT NOT NULL,
                created REAL NOT NULL, accessed REAL NOT NULL, expires REAL NOT NULL);
            CREATE TABLE attempts (bucket TEXT PRIMARY KEY, failures INTEGER NOT NULL,
                blocked_until REAL NOT NULL, last_attempt REAL NOT NULL);
            CREATE TABLE audit (id INTEGER PRIMARY KEY, timestamp REAL NOT NULL, actor TEXT NOT NULL,
                action TEXT NOT NULL, target TEXT, outcome TEXT NOT NULL);
        ''')
        connection.execute('INSERT INTO users VALUES (?,?,?,1,?)', ('owner', hashed, 'admin', now))
        connection.execute('INSERT INTO sessions VALUES (?,?,?,?,?)',
            (hmac.new(key, token.encode(), hashlib.sha256).hexdigest(), 'owner', now, now, now + 28800))
        connection.execute('INSERT INTO attempts VALUES (?,?,?,?)', ('user:failed', 3, now + 10, now))
        connection.execute('INSERT INTO audit VALUES (1,?,?,?,?,?)', (now, 'owner', 'login', 'fixture-address', 'ok'))
        connection.commit()
    service = ProjectService(database, ProjectStore(root), plugins=())
    project = service.create('owner')['project_id']
    return root, path, key, token, password, service, project


def test_dry_run_backup_preserved_sessions_and_identity_metadata(database, legacy):
    root, path, key, token, password, service, project = legacy
    source = path.read_bytes()
    original = service.read(project, 'main', 'owner')['project']
    with pytest.raises(PlannerError, match='AUTH_MIGRATION_REQUIRED'):
        AuthStore(root, database=database)
    preview = migrate_legacy(root, database)
    assert preview['applied'] is False and preview['counts'] == {'users': 1, 'sessions': 1, 'attempts': 1, 'audit': 1}
    assert path.read_bytes() == source
    with database.transaction() as connection:
        assert connection.execute(select(accounts)).first() is None
        old_reference = connection.execute(select(revisions.c.snapshot_ref)).scalar_one()
    report = migrate_legacy(root, database, apply=True, expected_digest=preview['source_digest'])
    assert report['applied'] and report['identity_map'] == preview['identity_map']
    assert path.read_bytes() == source and (root / 'system/session.key').read_bytes() == key
    auth = AuthStore(root, database=database)
    identity = auth.authenticate(token)['user_id']
    assert identity == preview['identity_map']['owner']
    assert auth.login('owner', password, 'new-address')['user']['user_id'] == identity
    assert service.read(project, 'main', identity)['project'] == original
    with database.transaction() as connection:
        assert connection.execute(select(revisions.c.snapshot_ref)).scalar_one() == old_reference
        assert connection.execute(select(revisions.c.author)).scalar_one() == identity
    backup = root / 'system/auth-backups' / (report['source_digest'] + '.sqlite')
    assert backup.is_file() and backup.stat().st_mode & 0o777 == 0o600
    assert migrate_legacy(root, database, apply=True)['reused'] is True
    serialized = json.dumps(report)
    assert token not in serialized and password not in serialized and '$argon2' not in serialized


def test_expected_source_and_nonempty_target_are_not_overwritten(database, legacy):
    root, path, _, _, _, _, _ = legacy
    preview = migrate_legacy(root, database)
    with closing(sqlite3.connect(path)) as connection:
        connection.execute("UPDATE users SET active=0 WHERE username='owner'")
        connection.commit()
    with pytest.raises(PlannerError, match='AUTH_SOURCE_CHANGED'):
        migrate_legacy(root, database, apply=True, expected_digest=preview['source_digest'])
    with database.transaction() as connection:
        assert connection.execute(select(accounts)).first() is None
    # A separate account in the destination is never replaced by an import.
    from sqlalchemy import insert
    with database.transaction(write=True) as connection:
        connection.execute(insert(accounts).values(id='u:' + '0' * 32, username='existing', password_hash='fixture',
            role='admin', active=1, deleted=0, created=time.time(), auth_epoch=0))
    with pytest.raises(PlannerError, match='AUTH_TARGET_NOT_EMPTY'):
        migrate_legacy(root, database, apply=True)


def test_dry_run_does_not_create_destination_database(legacy, monkeypatch):
    from aps_app.adapters.auth.auth import service_database
    root, path, _, _, _, _, _ = legacy
    monkeypatch.delenv('APS_DATABASE_URL', raising=False)
    target = service_database(root, migrate=False)
    before = path.read_bytes()
    try:
        assert not (root / 'system/jobs.sqlite').exists()
        assert migrate_legacy(root, target)['applied'] is False
        assert not (root / 'system/jobs.sqlite').exists()
        assert path.read_bytes() == before
    finally:
        target.close()


def test_lost_migration_receipt_is_reconciled_without_duplicate_accounts(database, legacy, monkeypatch):
    from aps_app.adapters.auth import migration
    root, _, _, token, _, _, _ = legacy
    original = migration.atomic_json
    def fail(*args, **kwargs):
        raise OSError('lost local receipt')
    monkeypatch.setattr(migration, 'atomic_json', fail)
    with pytest.raises(OSError, match='lost local receipt'):
        migrate_legacy(root, database, apply=True)
    assert AuthStore(root, database=database).authenticate(token)['username'] == 'owner'
    monkeypatch.setattr(migration, 'atomic_json', original)
    assert migrate_legacy(root, database, apply=True)['reused'] is True
    assert (root / 'system/auth-migration-1.0.json').exists()
    with database.transaction() as connection:
        assert len(connection.execute(select(accounts)).all()) == 1


def test_open_access_subject_is_separate_from_logins(database, legacy):
    root, _, _, _, _, service, _ = legacy
    project = service.create('open-access')['project_id']
    report = migrate_legacy(root, database, apply=True)
    assert report['service_aliases'] == {'open-access': 'local:open-access'}
    assert service.read(project, 'main', 'local:open-access')['project_id'] == project
    auth = AuthStore(root, database=database)
    user = auth.register('open-access', 'legacy-name-personal-password', 'test')['user']
    assert service.list(user['user_id']) == []


def test_ambiguous_legacy_subject_is_not_assigned_silently(database, legacy):
    root, path, _, _, _, service, _ = legacy
    service.create('open-access')
    with closing(sqlite3.connect(path)) as connection:
        connection.execute("INSERT INTO users SELECT 'open-access',password_hash,role,active,created FROM users WHERE username='owner'")
        connection.commit()
    with pytest.raises(PlannerError, match='AUTH_IDENTITY_AMBIGUOUS'):
        migrate_legacy(root, database, apply=True)
    with database.transaction() as connection:
        assert connection.execute(select(accounts)).first() is None


def test_source_cannot_be_selected_as_target_before_schema_writes(legacy, monkeypatch):
    from aps_app.adapters.auth.auth import service_database
    from aps_app.db.database import Database
    from aps_app.jobs.job_manager import JobManager
    from sqlalchemy import URL
    root, path, _, _, _, service, _ = legacy
    before = path.read_bytes()
    monkeypatch.setenv('APS_DATABASE_URL', str(URL.create('sqlite', database=str(path))))
    with pytest.raises(PlannerError, match='DATABASE_PATH_INVALID'):
        service_database(root)
    with pytest.raises(PlannerError, match='DATABASE_PATH_INVALID'):
        JobManager(service.store)
    target = Database.sqlite(path, migrate=False)
    try:
        with pytest.raises(PlannerError, match='AUTH_TARGET_INVALID'):
            migrate_legacy(root, target, apply=True)
    finally:
        target.close()
    assert path.read_bytes() == before


def test_migration_uses_runtime_secret_instead_of_unused_local_key(database, legacy, tmp_path, monkeypatch):
    from aps_app.adapters.auth import auth as auth_module
    root, _, key, token, _, _, _ = legacy
    secret = tmp_path / 'mounted-session-key'
    secret.write_bytes(key)
    monkeypatch.setattr(auth_module, 'SESSION_KEY_SECRET', secret)
    (root / 'system/session.key').write_bytes(b'unused-local-key' * 4)
    migrate_legacy(root, database, apply=True)
    assert AuthStore(root, database=database).authenticate(token)['username'] == 'owner'


def test_upgrade_session_projects_keeps_logged_in_accounts(tmp_path):
    from aps_app.adapters.auth.monitor import overview, presence
    from aps_app.db.database import Database, upgrade_schema
    from aps_app.db.schema import session_projects

    data = tmp_path / 'old'
    database = Database.sqlite(data / 'aps.sqlite', migrate=False)
    try:
        with database.transaction(write=True) as db:
            upgrade_schema(db, '0024_input_generation')
        auth = AuthStore(data, database=database)
        login = auth.register('member', 'legacy-account-password', 'localhost')
        owner = login['user']['user_id']
        service = ProjectService(database, ProjectStore(data), plugins=())
        project = service.create(owner)['project_id']
        database.migrate()
        principal = auth.authenticate(login['token'])
        assert principal['user_id'] == owner
        presence(auth, principal, 'tab', project)
        assert overview(auth)['users'][0]['open_projects'] == [project]
        auth.logout(login['token'])
        with database.transaction() as db:
            assert db.execute(select(session_projects)).first() is None
    finally:
        database.close()
