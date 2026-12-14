"""Argon2id accounts and revocable credentials in the shared service database."""

import fcntl
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import time
import uuid
from pathlib import Path

from argon2 import PasswordHasher, Type
from argon2.exceptions import VerificationError
from sqlalchemy import delete, func, insert, or_, select, update

from aps_app.db.database import Database
from aps_app.db.schema import (
    accounts,
    auth_attempts,
    auth_audit,
    auth_control,
    auth_migrations,
    auth_sessions,
    auth_tokens,
    members,
    projects,
    workspaces,
)
from planner.errors import PlannerError
from planner.storage.local_project_store import atomic_write, json_bytes

ROLE_LEVEL = {'viewer': 0, 'member': 1, 'planner': 2, 'admin': 3}
TOKEN_SCOPES = frozenset({'read', 'edit', 'run', 'fork', 'fork.project', 'docs.edit'})
TOKEN_AUDIENCES = frozenset({'aps-api-v1', 'aps-mcp-v1'})
IDE_TICKET_AUDIENCE = 'aps-ide-ticket-v1'
IDE_SESSION_AUDIENCE = 'aps-ide-session-v1'
MIGRATION_ID = 'auth-sqlite-1.0'
SESSION_KEY_SECRET = Path('/run/secrets/session_key')
ADMIN_SECRET = Path('/run/secrets/bootstrap_admin_password')


def service_database(data_root, *, migrate=True):
    return Database.for_root(data_root, migrate=migrate)


def server_auth(data_root, *, database=None, auth_store=None):
    auth = auth_store or AuthStore(data_root, database=database)
    bootstrap = ADMIN_SECRET
    if not bootstrap.is_file() and os.environ.get('APS_BOOTSTRAP_ADMIN_FILE'):
        bootstrap = Path(os.environ['APS_BOOTSTRAP_ADMIN_FILE'])
    if bootstrap.is_file():
        users = auth.users()
        if all(user['role'] == 'member' for user in users):
            names = {user['username'] for user in users}
            name, number = 'admin', 1
            while name in names:
                number += 1
                name = f'admin-{number}'
            try:
                auth.create_user(name, bootstrap.read_text().rstrip('\n'), 'admin', bootstrap=True)
            except PlannerError as error:
                # Another service sharing the database can finish bootstrap first.
                if error.symbol != 'BOOTSTRAP_CLOSED':
                    raise
            if name != 'admin':
                logging.getLogger(__name__).warning('Имя admin уже занято. Первый администратор APS — %s.', name)
    return auth


def load_session_key(root, *, key=None, create=True):
    """API, bootstrap and migration select the same configured key."""
    key_file = Path(root) / 'session.key'
    if key is None and SESSION_KEY_SECRET.is_file():
        key = SESSION_KEY_SECRET.read_bytes()
    if key is None:
        if create:
            with (Path(root) / '.session-key.lock').open('a+b') as stream:
                fcntl.flock(stream, fcntl.LOCK_EX)
                if not key_file.exists():
                    atomic_write(key_file, secrets.token_bytes(64))
                key_file.chmod(0o600)
                key = key_file.read_bytes()
        elif key_file.is_file():
            key = key_file.read_bytes()
    if not isinstance(key, bytes) or len(key) < 32:
        raise PlannerError('SESSION_KEY_INVALID', 'Нужен сохранённый session key не короче 32 bytes')
    return key


class AuthStore:
    """No credentials in projects, job envelopes, journals or browser storage."""

    def __init__(self, data_root, *, database=None, session_seconds=28800, idle_seconds=3600,
                 key=None, clock=time.time):
        self.root = Path(data_root) / 'system'
        self.database = database or service_database(data_root)
        self.clock, self.session_seconds, self.idle_seconds = clock, session_seconds, idle_seconds
        with self.database.transaction() as connection:
            migrated = connection.execute(select(auth_migrations.c.id).where(auth_migrations.c.id == MIGRATION_ID)).first()
            legacy = self.root / 'auth.sqlite'
            if (legacy.exists() or legacy.is_symlink()) and migrated is None:
                raise PlannerError('AUTH_MIGRATION_REQUIRED', 'Сначала выполните auth-migrate с проверкой и резервной копией')
        with self.database.transaction(write=True) as connection:
            control = self._control(connection)
            external_key = key is not None or SESSION_KEY_SECRET.is_file()
            if external_key:
                self.key = load_session_key(self.root, key=key, create=False)
            elif control['local_key'] is not None:
                self.key = bytes(control['local_key'])
            elif (self.root/'session.key').exists():
                self.key = load_session_key(self.root, create=False)
            else:
                self.key = secrets.token_bytes(64)
            digest = hashlib.sha256(self.key).hexdigest()
            if control['key_digest'] not in (None, digest):
                raise PlannerError('AUTH_KEY_MISMATCH', 'Службы этой базы должны использовать один сохранённый session key')
            connection.execute(update(auth_control).where(auth_control.c.id == 1).values(
                key_digest=digest, local_key=control['local_key'] if external_key else self.key))
        self.hasher = PasswordHasher(type=Type.ID, time_cost=3, memory_cost=65536, parallelism=4)
        self.dummy_hash = self.hasher.hash(secrets.token_urlsafe(32))

    def _control(self, connection):
        query = select(auth_control).where(auth_control.c.id == 1)
        if self.database.dialect == 'postgresql':
            query = query.with_for_update()
        return connection.execute(query).mappings().one()

    @staticmethod
    def _public(row):
        return {'user_id': row['id'], 'username': row['username'], 'role': row['role']}

    def _account(self, connection, identity, *, lock=False):
        column = accounts.c.id if isinstance(identity, str) and identity.startswith('u:') else accounts.c.username
        query = select(accounts).where(column == identity)
        if lock and self.database.dialect == 'postgresql':
            query = query.with_for_update()
        row = connection.execute(query).mappings().first()
        if row is None:
            raise PlannerError('USER_NOT_FOUND', 'Пользователь не найден')
        return row

    def resolve_user(self, identity, *, active_only=True):
        with self.database.transaction() as connection:
            row = self._account(connection, identity)
            if active_only and (not row['active'] or row['deleted']):
                raise PlannerError('USER_NOT_FOUND', 'Активный пользователь не найден')
            return self._public(row)

    def session_response(self, token):
        user = self.authenticate(token)
        return {'user': {key: user[key] for key in ('user_id', 'username', 'role')},
                'csrf_token': self.csrf(token), 'auth_required': True}

    def _audit(self, connection, actor, action, target, outcome='ok', *, actor_id=None):
        connection.execute(insert(auth_audit).values(timestamp=self.clock(), actor=actor, actor_id=actor_id,
                                                     action=action, target=target, outcome=outcome))

    def audit(self, actor, action, target, outcome='ok'):
        with self.database.transaction(write=True) as connection:
            row = connection.execute(select(accounts.c.id).where(accounts.c.username == actor)).first()
            self._audit(connection, actor, action, target, outcome, actor_id=row.id if row else None)

    def users(self):
        with self.database.transaction() as connection:
            return [self._public(row) | {key: row[key] for key in ('active', 'deleted', 'created')}
                    for row in connection.execute(select(accounts).order_by(accounts.c.username)).mappings()]

    @staticmethod
    def _password(password):
        if not isinstance(password, str) or not 12 <= len(password) <= 1024:
            raise PlannerError('PASSWORD_INVALID', 'Пароль должен содержать от 12 до 1024 символов')

    @staticmethod
    def _validate_username(username, role):
        if (not isinstance(username, str) or username in ('.', '..') or not re.fullmatch(r'[A-Za-z0-9_.-]{1,64}', username)
                or not isinstance(role, str) or role not in ROLE_LEVEL):
            raise PlannerError('USER_INVALID', 'Некорректные имя пользователя или роль')
        if username == 'admin' and role != 'admin':
            raise PlannerError('USER_INVALID', 'Имя admin зарезервировано для администратора')

    def _new_account(self, username, password, role):
        self._validate_username(username, role)
        self._password(password)
        return dict(id='u:' + uuid.uuid4().hex, username=username, password_hash=self.hasher.hash(password),
                    role=role, active=1, deleted=0, created=self.clock(), auth_epoch=0)

    def _insert_account(self, connection, account, actor):
        if connection.execute(select(accounts.c.id).where(accounts.c.username == account['username'])).first():
            raise PlannerError('USER_EXISTS', 'Имя пользователя уже занято')
        connection.execute(insert(accounts).values(**account))
        self._audit(connection, actor, 'create_user', account['id'])

    def create_user(self, username, password, role, *, bootstrap=False, actor='local-bootstrap'):
        if bootstrap and role != 'admin':
            raise PlannerError('USER_INVALID', 'Для bootstrap нужна роль администратора')
        account = self._new_account(username, password, role)
        with self.database.transaction(write=True) as connection:
            self._control(connection)
            if bootstrap and connection.execute(select(accounts.c.id).where(accounts.c.role != 'member').limit(1)).first():
                raise PlannerError('BOOTSTRAP_CLOSED', 'Bootstrap уже выполнен')
            self._insert_account(connection, account, actor)
        return account['id']

    def register(self, username, password, address):
        account = self._new_account(username, password, 'member')
        with self.database.transaction(write=True) as connection:
            self._control(connection)
            self._insert_account(connection, account, 'registration')
            return self._start_session(connection, account, address, self.clock())

    @staticmethod
    def _revoke(connection, row):
        connection.execute(delete(auth_sessions).where(auth_sessions.c.account_id == row['id']))
        connection.execute(update(auth_tokens).where(auth_tokens.c.account_id == row['id']).values(revoked=1))
        connection.execute(update(accounts).where(accounts.c.id == row['id']).values(auth_epoch=row['auth_epoch'] + 1))

    def rename_user(self, identity, username, actor):
        with self.database.transaction(write=True) as connection:
            self._control(connection)
            row = self._account(connection, identity, lock=True)
            if row['deleted']:
                raise PlannerError('USER_NOT_FOUND', 'Учётная запись удалена')
            self._validate_username(username, row['role'])
            if row['username'] == username:
                return
            if connection.execute(select(accounts.c.id).where(accounts.c.username == username)).first():
                raise PlannerError('USER_EXISTS', 'Имя пользователя уже занято')
            connection.execute(update(accounts).where(accounts.c.id == row['id']).values(username=username))
            self._revoke(connection, row)
            self._audit(connection, actor, 'rename_user', row['id'])

    def change_password(self, username, password, actor):
        self._password(password)
        hashed = self.hasher.hash(password)
        with self.database.transaction(write=True) as connection:
            self._control(connection)
            row = self._account(connection, username, lock=True)
            if row['deleted']:
                raise PlannerError('USER_NOT_FOUND', 'Учётная запись удалена')
            connection.execute(update(accounts).where(accounts.c.id == row['id']).values(password_hash=hashed))
            self._revoke(connection, row)
            self._audit(connection, actor, 'change_password', row['id'])

    def _protect_admin(self, connection, row):
        if row['role'] == 'admin' and row['active'] and not row['deleted']:
            count = connection.execute(select(func.count()).select_from(accounts).where(
                accounts.c.role == 'admin', accounts.c.active == 1, accounts.c.deleted == 0)).scalar_one()
            if count <= 1:
                raise PlannerError('LAST_ADMIN', 'Нельзя отключить последнего активного администратора')

    def set_access(self, username, role, active, actor):
        if not isinstance(role, str) or role not in ROLE_LEVEL or type(active) is not bool:
            raise PlannerError('USER_INVALID', 'Нужны известная роль и логическое active')
        with self.database.transaction(write=True) as connection:
            self._control(connection)
            row = self._account(connection, username, lock=True)
            if row['deleted']:
                raise PlannerError('USER_NOT_FOUND', 'Учётная запись удалена')
            if role != 'admin' or not active:
                self._protect_admin(connection, row)
            connection.execute(update(accounts).where(accounts.c.id == row['id']).values(role=role, active=int(active)))
            self._revoke(connection, row)
            self._audit(connection, actor, 'set_access', row['id'])

    def delete_user(self, username, actor):
        with self.database.transaction(write=True) as connection:
            self._control(connection)
            row = self._account(connection, username, lock=True)
            self._protect_admin(connection, row)
            connection.execute(update(accounts).where(accounts.c.id == row['id']).values(active=0, deleted=1))
            self._revoke(connection, row)
            self._audit(connection, actor, 'delete_user', row['id'])

    def audit_events(self, *, limit=200):
        with self.database.transaction() as connection:
            return [dict(row) for row in connection.execute(select(auth_audit).order_by(auth_audit.c.id.desc())
                    .limit(max(1, min(int(limit), 1000)))).mappings()]

    def token_hash(self, value):
        return hmac.new(self.key, value.encode(), hashlib.sha256).hexdigest()

    def csrf(self, token):
        return hmac.new(self.key, b'csrf:' + token.encode(), hashlib.sha256).hexdigest()

    def login(self, username, password, address):
        username = username if isinstance(username, str) else ''
        password = password if isinstance(password, str) else ''
        now = self.clock()
        buckets = ('user:' + username[:64], 'address:' + address)
        with self.database.transaction() as connection:
            for bucket in buckets:
                row = connection.execute(select(auth_attempts).where(auth_attempts.c.bucket == bucket)).mappings().first()
                if row and row['blocked_until'] > now:
                    raise PlannerError('LOGIN_THROTTLED', 'Слишком много попыток входа; повторите позднее')
            user = connection.execute(select(accounts).where(accounts.c.username == username)).mappings().first()
        try:
            self.hasher.verify(user['password_hash'] if user else self.dummy_hash, password[:1025])
            valid = user is not None and user['active'] and not user['deleted'] and len(password) <= 1024
        except VerificationError:
            valid = False
        with self.database.transaction(write=True) as connection:
            self._control(connection)
            live = self._account(connection, user['id'], lock=True) if user is not None else None
            valid = valid and live['active'] and not live['deleted'] and live['auth_epoch'] == user['auth_epoch']
            if not valid:
                for bucket in buckets:
                    previous = connection.execute(select(auth_attempts).where(auth_attempts.c.bucket == bucket)).mappings().first()
                    failures = previous['failures'] + 1 if previous and now - previous['last_attempt'] < 3600 else 1
                    wait = min(300., 2. ** min(9, max(0, failures - 3))) if failures >= 3 else 0.
                    connection.execute(delete(auth_attempts).where(auth_attempts.c.bucket == bucket))
                    connection.execute(insert(auth_attempts).values(bucket=bucket, failures=failures,
                        blocked_until=now + wait, last_attempt=now))
                self._audit(connection, username[:64], 'login', address, 'denied')
            else:
                connection.execute(delete(auth_attempts).where(auth_attempts.c.bucket.in_(buckets)))
                return self._start_session(connection, live, address, now)
        raise PlannerError('LOGIN_INVALID', 'Неверное имя пользователя или пароль')

    def _start_session(self, connection, user, address, now):
        token = secrets.token_urlsafe(48)
        connection.execute(delete(auth_sessions).where(or_(
            auth_sessions.c.expires < now, auth_sessions.c.accessed < now - self.idle_seconds)))
        connection.execute(insert(auth_sessions).values(token_hash=self.token_hash(token), account_id=user['id'],
            auth_epoch=user['auth_epoch'], created=now, accessed=now, expires=now + self.session_seconds))
        self._audit(connection, user['username'], 'login', address, actor_id=user['id'])
        return {'token': token, 'csrf_token': self.csrf(token), 'user': self._public(user)}

    def authenticate(self, token, *, minimum_role='viewer', csrf_token=None, mutation=False):
        if not isinstance(token, str) or not token or len(token) > 256:
            raise PlannerError('AUTH_REQUIRED', 'Нужен вход в систему')
        now = self.clock()
        with self.database.transaction(write=True) as connection:
            row = connection.execute(select(auth_sessions).where(
                auth_sessions.c.token_hash == self.token_hash(token))).mappings().first()
            user = self._account(connection, row['account_id'], lock=True) if row else None
            if (user is None or not user['active'] or user['deleted'] or row['auth_epoch'] != user['auth_epoch']
                    or row['expires'] <= now or row['accessed'] < now - self.idle_seconds):
                raise PlannerError('AUTH_REQUIRED', 'Сессия истекла; войдите снова')
            if ROLE_LEVEL[user['role']] < ROLE_LEVEL[minimum_role]:
                raise PlannerError('ROLE_FORBIDDEN', 'Недостаточно прав для операции')
            if mutation and (not isinstance(csrf_token, str) or not hmac.compare_digest(
                    self.csrf(token).encode(), csrf_token.encode())):
                raise PlannerError('CSRF_INVALID', 'Запрос не подтвердил CSRF token')
            connection.execute(update(auth_sessions).where(auth_sessions.c.token_hash == row['token_hash']).values(accessed=now))
            return self._public(user) | {'auth_epoch': user['auth_epoch'], 'session_hash': row['token_hash']}

    def logout(self, token):
        with self.database.transaction(write=True) as connection:
            connection.execute(delete(auth_sessions).where(auth_sessions.c.token_hash == self.token_hash(token)))

    def issue_token(self, principal, *, project_id, scopes, audience='aps-api-v1', ttl_seconds=3600, agent_id=None):
        return self._issue_project_token(principal, project_id=project_id, scopes=scopes, audience=audience,
            ttl_seconds=ttl_seconds, agent_id=agent_id, audiences=TOKEN_AUDIENCES)

    def _issue_project_token(self, principal, *, project_id, scopes, audience, ttl_seconds, agent_id, audiences, check=None, parent_session=None):
        if (not isinstance(project_id, str) or not 1 <= len(project_id) <= 80
                or not isinstance(scopes, list) or not scopes or any(not isinstance(item, str) for item in scopes)
                or not set(scopes) <= TOKEN_SCOPES or 'read' not in scopes
                or not isinstance(audience, str) or audience not in audiences
                or type(ttl_seconds) is not int or not 60 <= ttl_seconds <= 30 * 86400
                or agent_id is not None and (not isinstance(agent_id, str) or not 1 <= len(agent_id) <= 128)):
            raise PlannerError('TOKEN_POLICY_INVALID', 'Нужны разрешённые scope, audience и срок от минуты до 30 дней')
        secret, identifier, now = 'aps_' + secrets.token_urlsafe(48), uuid.uuid4().hex, self.clock()
        with self.database.transaction(write=True) as connection:
            self._control(connection)
            user = self._account(connection, principal['user_id'], lock=True)
            if not user['active'] or user['deleted'] or user['auth_epoch'] != principal['auth_epoch']:
                raise PlannerError('AUTH_REQUIRED', 'Сессия отозвана; войдите снова')
            project_query = select(projects.c.id).where(projects.c.id == project_id)
            if self.database.dialect == 'postgresql':
                project_query = project_query.with_for_update()
            # Serialize issuance with grant changes so a token cannot appear
            # just after the same membership's revocation committed.
            connection.execute(project_query).first()
            policy = connection.execute(select(members.c.policy).join(projects, projects.c.id == members.c.project_id).where(
                members.c.project_id == project_id, members.c.user_id == user['id'], projects.c.ready == 1)).scalar_one_or_none()
            if policy is None or not set(scopes) <= set(json.loads(policy)['capabilities']):
                raise PlannerError('PROJECT_FORBIDDEN', 'Токен не может получить больше прав, чем участник проекта')
            if check is not None:
                check(connection, user['id'], json.loads(policy))
            if parent_session is not None:
                self._parent_session(connection, parent_session, user['id'], user['auth_epoch'])
            connection.execute(insert(auth_tokens).values(id=identifier, token_hash=self.token_hash(secret), account_id=user['id'],
                auth_epoch=user['auth_epoch'], project_id=project_id, scopes=json_bytes(sorted(set(scopes))).decode(),
                audience=audience, agent_id=agent_id, parent_session_hash=parent_session,
                created=now, expires=now + ttl_seconds, revoked=0))
            self._audit(connection, user['username'], 'issue_token', identifier, actor_id=user['id'])
        return {'id': identifier, 'token': secret, 'expires': now + ttl_seconds, 'project_id': project_id,
                'scopes': sorted(set(scopes)), 'audience': audience, 'agent_id': agent_id}

    @staticmethod
    def _ide_identity(workspace_id, generation):
        if not isinstance(workspace_id, str) or not re.fullmatch('[a-f0-9]{32}', workspace_id) or type(generation) is not int or not 1 <= generation < 2**63:
            raise PlannerError('WORKSPACE_RUNTIME_INVALID', 'Нужны workspace ID и поколение исполнителя')
        return f'ide:{workspace_id}:{generation}'

    @staticmethod
    def _workspace_access(connection, project_id, workspace_id, actor, policy):
        from aps_app.projects.access import require
        require(policy, 'read', path='')
        require(policy, 'edit')
        row = connection.execute(select(workspaces.c.id).where(workspaces.c.id == workspace_id,
            workspaces.c.project_id == project_id, workspaces.c.user_id == actor)).first()
        if row is None:
            raise PlannerError('WORKSPACE_NOT_FOUND', 'Рабочая область не найдена или недоступна')

    def issue_ide_ticket(self, principal, *, project_id, workspace_id, generation):
        """A short one-use handoff for a ready private runtime, never an API credential."""
        identity = self._ide_identity(workspace_id, generation)
        if not isinstance(principal.get('session_hash'), str):
            raise PlannerError('AUTH_REQUIRED', 'Открытие IDE требует пользовательского сеанса')
        return self._issue_project_token(principal, project_id=project_id, scopes=['read', 'edit'],
            audience=IDE_TICKET_AUDIENCE, ttl_seconds=120, agent_id=identity, audiences={IDE_TICKET_AUDIENCE},
            check=lambda connection, actor, policy: self._workspace_access(connection, project_id, workspace_id, actor, policy),
            parent_session=principal['session_hash'])

    def issue_workspace_token(self, principal, *, project_id, workspace_id):
        """Controller bootstrap for the IDE extension, bounded by its browser login."""
        self._ide_identity(workspace_id, 1)
        if not isinstance(principal.get('session_hash'), str):
            raise PlannerError('AUTH_REQUIRED', 'Подключение IDE требует пользовательского сеанса')
        with self.database.transaction() as connection:
            raw = connection.execute(select(members.c.policy).where(members.c.project_id == project_id,
                members.c.user_id == principal['user_id'])).scalar_one_or_none()
            if raw is None:
                raise PlannerError('PROJECT_NOT_FOUND', 'Проект не найден или недоступен')
            scopes = [item for item in ('read', 'edit', 'run') if item in json.loads(raw)['capabilities']]
        return self._issue_project_token(principal, project_id=project_id, scopes=scopes,
            audience='aps-api-v1', ttl_seconds=600, agent_id='workspace:' + workspace_id,
            audiences=TOKEN_AUDIENCES, parent_session=principal['session_hash'],
            check=lambda connection, actor, policy: self._workspace_access(connection, project_id, workspace_id, actor, policy))

    def _parent_session(self, connection, session_hash, actor, epoch):
        parent = connection.execute(select(auth_sessions).where(auth_sessions.c.token_hash == session_hash,
            auth_sessions.c.account_id == actor)).mappings().first()
        now = self.clock()
        if (parent is None or parent['auth_epoch'] != epoch or parent['expires'] <= now
                or parent['accessed'] < now - self.idle_seconds):
            raise PlannerError('AUTH_REQUIRED', 'Родительский сеанс IDE завершён или истёк')

    def exchange_ide_ticket(self, token, *, project_id, workspace_id, generation, existing_token=None):
        """Atomically consume a ticket and issue a revocable IDE-only browser session."""
        identity = self._ide_identity(workspace_id, generation)
        if not isinstance(token, str) or not token or len(token) > 256:
            raise PlannerError('AUTH_REQUIRED', 'Нужен действующий ticket IDE')
        now, secret, identifier = self.clock(), 'aps_' + secrets.token_urlsafe(48), uuid.uuid4().hex
        with self.database.transaction(write=True) as connection:
            self._control(connection)
            ticket = connection.execute(select(auth_tokens).where(auth_tokens.c.token_hash == self.token_hash(token))).mappings().first()
            if (ticket is None or ticket['audience'] != IDE_TICKET_AUDIENCE or ticket['agent_id'] != identity
                    or ticket['project_id'] != project_id or ticket['revoked'] or ticket['expires'] <= now):
                raise PlannerError('AUTH_REQUIRED', 'Ticket IDE истёк, использован или относится к другому workspace')
            user = self._account(connection, ticket['account_id'], lock=True)
            if not user['active'] or user['deleted'] or user['auth_epoch'] != ticket['auth_epoch']:
                raise PlannerError('AUTH_REQUIRED', 'Доступ пользователя отозван')
            query = select(projects).where(projects.c.id == project_id)
            if self.database.dialect == 'postgresql':
                query = query.with_for_update()
            project = connection.execute(query).mappings().first()
            policy = connection.execute(select(members.c.policy).where(members.c.project_id == project_id,
                members.c.user_id == user['id'])).scalar_one_or_none()
            if project is None or not project['ready'] or policy is None:
                raise PlannerError('PROJECT_NOT_FOUND', 'Проект не найден или недоступен')
            self._workspace_access(connection, project_id, workspace_id, user['id'], json.loads(policy))
            self._parent_session(connection, ticket['parent_session_hash'], user['id'], user['auth_epoch'])
            consumed = connection.execute(update(auth_tokens).where(auth_tokens.c.id == ticket['id'],
                auth_tokens.c.revoked == 0).values(revoked=1))
            if consumed.rowcount != 1:
                raise PlannerError('AUTH_REQUIRED', 'Ticket IDE уже использован или отозван')
            previous = connection.execute(select(auth_tokens).where(auth_tokens.c.token_hash == self.token_hash(existing_token))).mappings().first() \
                if isinstance(existing_token, str) and 0 < len(existing_token) <= 256 else None
            if (previous is not None and previous['audience'] == IDE_SESSION_AUDIENCE and not previous['revoked']
                    and previous['expires'] > now and previous['account_id'] == user['id']
                    and previous['project_id'] == project_id and previous['agent_id'] == identity
                    and previous['auth_epoch'] == user['auth_epoch'] and previous['parent_session_hash'] == ticket['parent_session_hash']):
                changed = connection.execute(update(auth_tokens).where(auth_tokens.c.id == previous['id'], auth_tokens.c.revoked == 0)
                    .values(expires=now + 600))
                if changed.rowcount != 1:
                    raise PlannerError('AUTH_REQUIRED', 'Сеанс IDE отозван')
                identifier, secret = previous['id'], existing_token
            else:
                connection.execute(insert(auth_tokens).values(id=identifier, token_hash=self.token_hash(secret),
                    account_id=user['id'], auth_epoch=user['auth_epoch'], project_id=project_id,
                    scopes=json_bytes(['edit', 'read']).decode(), audience=IDE_SESSION_AUDIENCE,
                    agent_id=identity, parent_session_hash=ticket['parent_session_hash'], created=now, expires=now + 600, revoked=0))
            self._audit(connection, user['username'], 'exchange_ide_ticket', identifier, actor_id=user['id'])
        return {'id': identifier, 'token': secret, 'expires': now + 600, 'project_id': project_id,
                'workspace_id': workspace_id, 'generation': generation}

    def authenticate_token(self, token, *, audience):
        if not isinstance(token, str) or not token or len(token) > 256:
            raise PlannerError('AUTH_REQUIRED', 'Нужен токен доступа')
        with self.database.transaction() as connection:
            row = connection.execute(select(auth_tokens, accounts.c.username, accounts.c.active, accounts.c.deleted,
                accounts.c.auth_epoch.label('current_epoch')).join(accounts, accounts.c.id == auth_tokens.c.account_id)
                .where(auth_tokens.c.token_hash == self.token_hash(token))).mappings().first()
            if (row is None or row['revoked'] or row['expires'] <= self.clock() or not row['active']
                    or row['deleted'] or row['auth_epoch'] != row['current_epoch']):
                raise PlannerError('AUTH_REQUIRED', 'Токен истёк или отозван')
            if row['audience'] != audience:
                raise PlannerError('TOKEN_AUDIENCE', 'Токен предназначен для другого сервиса')
            if row['parent_session_hash'] is not None or row['audience'] in {IDE_TICKET_AUDIENCE, IDE_SESSION_AUDIENCE}:
                self._parent_session(connection, row['parent_session_hash'], row['account_id'], row['current_epoch'])
            return {'user_id': row['account_id'], 'username': row['username'], 'role': 'viewer',
                    'credential_id': row['id'], 'agent_id': row['agent_id'], 'project_id': row['project_id'],
                    'scopes': json.loads(row['scopes'])}

    def tokens(self, user_id, *, project_id=None, audience=None):
        query = select(auth_tokens).where(auth_tokens.c.account_id == user_id)
        if project_id is not None:
            query = query.where(auth_tokens.c.project_id == project_id)
        if audience is not None:
            query = query.where(auth_tokens.c.audience == audience)
        with self.database.transaction() as connection:
            return [{key: (json.loads(row[key]) if key == 'scopes' else row[key]) for key in
                     ('id', 'project_id', 'scopes', 'audience', 'agent_id', 'created', 'expires', 'revoked')}
                    for row in connection.execute(query.order_by(auth_tokens.c.created.desc()).limit(200)).mappings()]

    def revoke_workspace_tokens(self, user_id, project_id, workspace_id):
        self._ide_identity(workspace_id, 1)
        with self.database.transaction(write=True) as connection:
            self._control(connection)
            changed = connection.execute(update(auth_tokens).where(auth_tokens.c.account_id == user_id,
                auth_tokens.c.project_id == project_id, or_(auth_tokens.c.agent_id == 'workspace:' + workspace_id,
                    auth_tokens.c.agent_id.like('workspace:' + workspace_id + ':%'),
                    auth_tokens.c.agent_id.like('ide:' + workspace_id + ':%'))).values(revoked=1))
            self._audit(connection, user_id, 'disconnect_workspace', workspace_id, actor_id=user_id)
            return changed.rowcount

    def revoke_token(self, user_id, token_id):
        with self.database.transaction(write=True) as connection:
            changed = connection.execute(update(auth_tokens).where(auth_tokens.c.id == token_id,
                auth_tokens.c.account_id == user_id).values(revoked=1))
            if changed.rowcount != 1:
                raise PlannerError('TOKEN_NOT_FOUND', 'Токен не найден')
            self._audit(connection, user_id, 'revoke_token', token_id, actor_id=user_id)
