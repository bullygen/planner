"""Explicit, versioned import of legacy auth.sqlite, retaining the source and key."""

import fcntl
import hashlib
import math
import os
import re
import sqlite3
import time
import uuid
from pathlib import Path
from urllib.parse import quote

from argon2 import Type, extract_parameters
from sqlalchemy import func, insert, inspect, select, update

from aps_app.adapters.auth.auth import MIGRATION_ID, ROLE_LEVEL, load_session_key
from aps_app.db.schema import (
    accounts,
    auth_attempts,
    auth_audit,
    auth_control,
    auth_migrations,
    auth_sessions,
    branches,
    drafts,
    members,
    projects,
    revisions,
    submissions,
)
from planner.errors import PlannerError
from planner.storage.local_project_store import atomic_json, digest, file_digest, fsync_directory, json_bytes

SUBJECT_COLUMNS = ((projects, projects.c.owner), (branches, branches.c.owner),
    (members, members.c.user_id), (revisions, revisions.c.author),
    (drafts, drafts.c.user_id), (submissions, submissions.c.user_id))


def _read(connection):
    connection.row_factory = sqlite3.Row
    rows = {name: [dict(row) for row in connection.execute('SELECT * FROM ' + name + ' ORDER BY ' + key)]
            for name, key in (('users', 'username'), ('sessions', 'token_hash'), ('attempts', 'bucket'), ('audit', 'id'))}
    names = {row['username'] for row in rows['users']}
    for row in rows['users']:
        if (not isinstance(row['username'], str) or not re.fullmatch(r'[A-Za-z0-9_.-]{1,64}', row['username'])
                or not isinstance(row['role'], str) or row['role'] not in ROLE_LEVEL
                or row['active'] not in (0, 1) or not isinstance(row['password_hash'], str)
                or extract_parameters(row['password_hash']).type != Type.ID):
            raise PlannerError('AUTH_MIGRATION_INVALID', 'Некорректная исходная учётная запись')
    for row in rows['sessions']:
        if row['username'] not in names or not re.fullmatch(r'[a-f0-9]{64}', row['token_hash']):
            raise PlannerError('AUTH_MIGRATION_INVALID', 'Некорректная исходная сессия')
    for table in rows.values():
        for row in table:
            if any(isinstance(value, float) and not math.isfinite(value) for value in row.values()):
                raise PlannerError('AUTH_MIGRATION_INVALID', 'Времена исходных записей должны быть конечными')
    return rows


def _target(connection):
    available = set(inspect(connection).get_table_names())
    receipt = (connection.execute(select(auth_migrations).where(auth_migrations.c.id == MIGRATION_ID)).mappings().first()
               if 'auth_migrations' in available else None)
    count = connection.execute(select(func.count()).select_from(accounts)).scalar_one() if 'accounts' in available else 0
    return receipt, count


def migrate_legacy(data_root, database, *, apply=False, expected_digest=None, key=None):
    root = Path(data_root) / 'system'
    source_path = root / 'auth.sqlite'
    if not source_path.is_file():
        raise PlannerError('AUTH_SOURCE_MISSING', 'Прежняя auth.sqlite не найдена')
    if database.dialect == 'sqlite':
        target_path = Path(database.engine.url.database)
        if (target_path.resolve() == source_path.resolve()
                or target_path.resolve().is_relative_to((root / 'auth-backups').resolve())
                or target_path.exists() and target_path.samefile(source_path)):
            raise PlannerError('AUTH_TARGET_INVALID', 'Источник и резервные копии нельзя использовать как целевую базу')
    key = load_session_key(root, key=key, create=False)
    key_digest = hashlib.sha256(key).hexdigest()
    # A private lock coordinates local invocations; the database row coordinates
    # services on different hosts. Scientific files and old requests are untouched.
    with (root / '.auth-migration.lock').open('a+b') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        with sqlite3.connect('file:' + quote(str(source_path.resolve())) + '?mode=ro', uri=True) as source:
            source.execute('BEGIN')
            try:
                rows = _read(source)
            except (sqlite3.DatabaseError, KeyError, TypeError, ValueError) as error:
                raise PlannerError('AUTH_MIGRATION_INVALID', 'Прежняя база не соответствует схеме AuthStore') from error
            source_digest = digest({'rows': rows, 'key_digest': key_digest})
            if expected_digest is not None and expected_digest != source_digest:
                raise PlannerError('AUTH_SOURCE_CHANGED', 'Исходная база изменилась после dry-run')
            identities = {name: 'u:' + uuid.uuid5(uuid.NAMESPACE_URL, 'aps-auth:' + key_digest + ':' + name).hex
                          for name in (row['username'] for row in rows['users'])}
            report = {'format_id': MIGRATION_ID, 'source_digest': source_digest,
                      'counts': {name: len(value) for name, value in rows.items()},
                      'identity_map': identities, 'source_preserved': True, 'applied': False,
                      'service_aliases': {} if 'open-access' in identities else {'open-access': 'local:open-access'}}
            if database.dialect == 'sqlite' and not Path(database.engine.url.database).exists() and not apply:
                return report
            if apply:
                database.migrate()
            with database.transaction() as connection:
                receipt, count = _target(connection)
                if receipt is not None:
                    if receipt['source_digest'] != source_digest:
                        raise PlannerError('AUTH_SOURCE_CHANGED', 'Прежняя база изменилась после принятой миграции')
                    backup = root / 'auth-backups' / (source_digest + '.sqlite')
                    if not backup.is_file():
                        raise PlannerError('AUTH_BACKUP_MISSING', 'Принятая миграция требует сохранённой резервной копии')
                    with sqlite3.connect('file:' + quote(str(backup.resolve())) + '?mode=ro', uri=True) as saved:
                        if _read(saved) != rows:
                            raise PlannerError('AUTH_BACKUP_INVALID', 'Резервная копия миграции повреждена')
                    report.update(applied=True, reused=True, backup=str(backup), backup_sha256=file_digest(backup))
                    if apply:
                        # Recover an acknowledgement lost after the SQL commit.
                        atomic_json(root / 'auth-migration-1.0.json', report)
                        (root / 'auth-migration-1.0.json').chmod(0o600)
                    return report
                if count:
                    raise PlannerError('AUTH_TARGET_NOT_EMPTY', 'Перенос не перезаписывает существующие аккаунты')
                if 'open-access' in identities:
                    available = set(inspect(connection).get_table_names())
                    if any(table.name in available and connection.execute(select(column).where(
                            column == 'open-access').limit(1)).first() for table, column in SUBJECT_COLUMNS):
                        raise PlannerError('AUTH_IDENTITY_AMBIGUOUS',
                            'Нельзя автоматически различить прежний открытый режим и одноимённый аккаунт')
            if not apply:
                return report
            backup_root = root / 'auth-backups'
            backup_root.mkdir(mode=0o700, exist_ok=True)
            backup_root.chmod(0o700)
            backup = backup_root / (source_digest + '.sqlite')
            if not backup.exists():
                backup.touch(mode=0o600, exist_ok=False)
                try:
                    with sqlite3.connect(backup) as target:
                        source.backup(target)
                        if _read(target) != rows:
                            raise PlannerError('AUTH_BACKUP_INVALID', 'Резервная копия не совпала с исходным снимком')
                except BaseException:
                    backup.unlink(missing_ok=True)
                    raise
                with backup.open('rb') as stream:
                    os.fsync(stream.fileno())
                fsync_directory(backup_root)
            else:
                with sqlite3.connect('file:' + quote(str(backup.resolve())) + '?mode=ro', uri=True) as target:
                    if _read(target) != rows:
                        raise PlannerError('AUTH_BACKUP_INVALID', 'Сохранённая резервная копия повреждена')
            with database.transaction(write=True) as connection:
                query = select(auth_control).where(auth_control.c.id == 1)
                if database.dialect == 'postgresql':
                    query = query.with_for_update()
                control = connection.execute(query).mappings().one()
                receipt, count = _target(connection)
                if receipt is not None or count:
                    raise PlannerError('AUTH_TARGET_CHANGED', 'Целевая база изменилась после проверки')
                if control['key_digest'] not in (None, key_digest):
                    raise PlannerError('AUTH_KEY_MISMATCH', 'Целевая база закреплена за другим session key')
                for row in rows['users']:
                    connection.execute(insert(accounts).values(**row, id=identities[row['username']], deleted=0, auth_epoch=0))
                for row in rows['sessions']:
                    connection.execute(insert(auth_sessions).values(
                        **{k: v for k, v in row.items() if k != 'username'}, account_id=identities[row['username']], auth_epoch=0))
                for row in rows['attempts']:
                    connection.execute(insert(auth_attempts).values(**row))
                for row in rows['audit']:
                    connection.execute(insert(auth_audit).values(**{k: v for k, v in row.items() if k != 'id'},
                        actor_id=(identities | report['service_aliases']).get(row['actor']), legacy_id=row['id']))
                for username, user_id in (identities | report['service_aliases']).items():
                    for table, column in SUBJECT_COLUMNS:
                        connection.execute(update(table).where(column == username).values({column.name: user_id}))
                connection.execute(update(auth_control).where(auth_control.c.id == 1).values(key_digest=key_digest))
                connection.execute(insert(auth_migrations).values(id=MIGRATION_ID, source_digest=source_digest,
                    created=time.time(), counts=json_bytes(report['counts']).decode()))
            report.update(applied=True, backup=str(backup), backup_sha256=file_digest(backup))
            atomic_json(root / 'auth-migration-1.0.json', report)
            (root / 'auth-migration-1.0.json').chmod(0o600)
            return report
