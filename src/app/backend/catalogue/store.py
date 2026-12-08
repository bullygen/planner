"""Immutable environment manifests with versioned administrative approval."""

import json
import re
from contextlib import nullcontext

from sqlalchemy import insert, select, update

from aps_app.catalogue.manifest import validate_environment
from aps_app.db.schema import compute_environments, environment_manifests
from planner.errors import PlannerError
from planner.storage.local_project_store import json_bytes


class EnvironmentStore:
    def __init__(self, database):
        self.database = database

    def publish(self, identifier, manifest, *, expected_revision=0, label=None, enabled=True):
        if (not isinstance(identifier, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,79}', identifier)
                or type(expected_revision) is not int or expected_revision < 0 or type(enabled) is not bool
                or label is not None and (not isinstance(label, str) or not 1 <= len(label) <= 256)):
            raise PlannerError('ENVIRONMENT_INVALID', 'Нужны ID, revision и настройки окружения')
        manifest = validate_environment(manifest)
        with self.database.transaction(write=True) as connection:
            if self.database.dialect == 'postgresql':
                from sqlalchemy import text
                # Serialize creation as well as updates; no privilege is granted by an ID collision.
                connection.execute(text('SELECT pg_advisory_xact_lock(:key)'), {'key': 1095783218})
            row = connection.execute(select(compute_environments).where(compute_environments.c.id == identifier)).mappings().first()
            if (row['revision'] if row else 0) != expected_revision:
                raise PlannerError('ENVIRONMENT_REVISION_CONFLICT', 'Настройка окружения уже изменилась')
            document = json_bytes(manifest).decode()
            saved = connection.execute(select(environment_manifests.c.document).where(environment_manifests.c.digest == manifest['digest'])).scalar_one_or_none()
            if saved is None:
                connection.execute(insert(environment_manifests).values(digest=manifest['digest'], document=document))
            elif saved != document:
                raise PlannerError('ENVIRONMENT_MANIFEST_CHANGED', 'Неизменяемый manifest уже сохранён с другим содержимым')
            values = {'manifest_digest': manifest['digest'], 'revision': expected_revision + 1,
                      'label': label or identifier, 'enabled': int(enabled)}
            if row is None:
                connection.execute(insert(compute_environments).values(id=identifier, **values))
            else:
                connection.execute(update(compute_environments).where(compute_environments.c.id == identifier).values(**values))
        return self.get(identifier)

    def get(self, identifier, *, revision=None, connection=None, lock=False):
        with (nullcontext(connection) if connection is not None else self.database.transaction()) as active:
            query = select(compute_environments).where(compute_environments.c.id == identifier)
            if lock and self.database.dialect == 'postgresql':
                query = query.with_for_update()
            row = active.execute(query).mappings().first()
            if row is None:
                raise PlannerError('ENVIRONMENT_NOT_FOUND', 'Окружение не найдено')
            if revision is not None and row['revision'] != revision:
                raise PlannerError('ENVIRONMENT_REVISION_CONFLICT', 'Выбранная версия окружения изменилась')
            return dict(row) | {'enabled': bool(row['enabled'])}

    def manifest(self, manifest_digest, *, connection=None):
        with (nullcontext(connection) if connection is not None else self.database.transaction()) as active:
            value = active.execute(select(environment_manifests.c.document).where(environment_manifests.c.digest == manifest_digest)).scalar_one_or_none()
            if value is None:
                raise PlannerError('ENVIRONMENT_NOT_FOUND', 'Manifest не найден')
            return validate_environment(json.loads(value))

    def select(self, identifier, revision, *, connection=None):
        record = self.get(identifier, revision=revision, connection=connection, lock=connection is not None)
        if not record['enabled']:
            raise PlannerError('ENVIRONMENT_DISABLED', 'Окружение отключено для новых запусков')
        return record, self.manifest(record['manifest_digest'], connection=connection)

    def list(self):
        with self.database.transaction() as connection:
            return [dict(row) | {'enabled': bool(row['enabled'])} for row in connection.execute(
                select(compute_environments).order_by(compute_environments.c.id).limit(200)).mappings()]
