"""Bounded SQLAlchemy transactions for local SQLite and server PostgreSQL."""

import os
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import URL, create_engine, event, inspect, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.pool import NullPool

from aps_app.db import schema
from planner.errors import PlannerError


class Database:
    def __init__(self, url, *, migrate=True):
        self.engine = create_engine(url, poolclass=NullPool, hide_parameters=True,
                                    connect_args={'timeout': 30} if str(url).startswith('sqlite') else {})
        self.dialect = self.engine.dialect.name
        if self.dialect not in {'sqlite', 'postgresql'}:
            raise PlannerError('DATABASE_BACKEND_UNSUPPORTED', 'Поддерживаются SQLite и PostgreSQL')
        if self.dialect == 'sqlite':
            @event.listens_for(self.engine, 'connect')
            def configure(connection, _record):
                connection.isolation_level = None
                connection.execute('PRAGMA busy_timeout=30000')
                connection.execute('PRAGMA foreign_keys=ON')
        if migrate:
            self.migrate()

    @classmethod
    def sqlite(cls, path, **options):
        path = Path(path).absolute()
        path.parent.mkdir(parents=True, exist_ok=True)
        return cls(URL.create('sqlite', database=str(path)), **options)

    @classmethod
    def for_root(cls, data_root, *, url=None, migrate=True):
        """Use one metadata backend without converting a legacy credential source."""
        base = Path(data_root)
        root = base / 'system'
        local = base / 'aps.sqlite'
        selected = url or os.environ.get('APS_DATABASE_URL')
        if not selected and (root / 'jobs.sqlite').exists():
            raise PlannerError('DATABASE_PATH_INVALID', 'Укажите рабочую базу APS через APS_DATABASE_URL.')
        parsed = make_url(selected) if selected else URL.create('sqlite', database=str(local.absolute()))
        if parsed.get_backend_name() == 'sqlite':
            if not parsed.database or parsed.database == ':memory:' or parsed.database.startswith('file:') or 'uri' in parsed.query:
                raise PlannerError('DATABASE_PATH_INVALID', 'Для службы нужна обычная локальная SQLite база в файле')
            path, source = Path(parsed.database), root / 'auth.sqlite'
            if (path.resolve() == source.resolve() or path.resolve().is_relative_to((root / 'auth-backups').resolve())
                    or path.exists() and source.exists() and path.samefile(source)):
                raise PlannerError('DATABASE_PATH_INVALID', 'Прежняя база credentials и её backup не являются целевой базой службы')
            if not selected and path.is_symlink():
                raise PlannerError('DATABASE_PATH_INVALID', 'Для локального хранилища нужен обычный файл SQLite')
            path.absolute().parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            if not path.exists():
                try:
                    path.touch(mode=0o600, exist_ok=False)
                except FileExistsError:
                    pass
            if not selected and path == local.absolute():
                path.chmod(0o600)
        return cls(parsed, migrate=migrate)

    @contextmanager
    def transaction(self, *, write=False):
        with self.engine.connect() as connection:
            if self.dialect == 'sqlite':
                connection.exec_driver_sql('BEGIN IMMEDIATE' if write else 'BEGIN')
            else:
                connection.begin()
            try:
                yield connection
                connection.commit()
            except BaseException:
                connection.rollback()
                raise

    def migrate(self):
        with self.transaction(write=True) as connection:
            if self.dialect == 'postgresql':
                connection.execute(text('SELECT pg_advisory_xact_lock(:key)'), {'key': 1095783217})

            tables = set(inspect(connection).get_table_names())
            if not tables:
                schema.metadata.create_all(connection, checkfirst=False)
                schema.version.create(connection)
                connection.execute(schema.auth_control.insert(), {'id': 1})
                connection.execute(schema.resource_control.insert(), {'id': 1})
                connection.execute(schema.installation_settings.insert(), {'name': 'resource-policy'})
                connection.execute(schema.version.insert(), {'version_num': schema.SERVICE_REVISION})
            else:
                revision = connection.scalars(select(schema.version)).all() if schema.version.name in tables else []
                current = set(schema.metadata.tables) | {schema.version.name}
                # Preserve the old conversations on disk. A new installation never creates them.
                added = (schema.mcp_connections, schema.mcp_requests)
                if (revision == ['0025_session_projects'] and
                        tables == (current - {item.name for item in added}) | {'agent_chats'}):
                    for table in added:
                        table.create(connection)
                    connection.execute(schema.version.update().values(version_num=schema.SERVICE_REVISION))
                elif tables - {'agent_chats'} != current or revision != [schema.SERVICE_REVISION]:
                    raise PlannerError('METADATA_LAYOUT_INVALID', 'Укажите пустую базу или базу текущей версии APS')
        if self.dialect == 'sqlite':
            with self.engine.connect() as connection:
                connection.exec_driver_sql('PRAGMA journal_mode=WAL')

    def close(self):
        self.engine.dispose()
