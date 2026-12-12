"""Bounded SQLAlchemy transactions for local SQLite and server PostgreSQL."""

import os
from contextlib import contextmanager
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import URL, create_engine, event, text
from sqlalchemy.engine import make_url
from sqlalchemy.pool import NullPool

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
                connection.execute('PRAGMA journal_mode=WAL')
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
        legacy = root / 'jobs.sqlite'
        local = base / 'aps.sqlite'
        if legacy.exists() and local.exists() and not (url or os.environ.get('APS_DATABASE_URL')):
            raise PlannerError('DATABASE_PATH_INVALID', 'Найдены две базы APS. Укажите нужную через APS_DATABASE_URL.')
        selected = url or os.environ.get('APS_DATABASE_URL')
        parsed = make_url(selected) if selected else URL.create('sqlite', database=str((legacy if legacy.exists() else local).absolute()))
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
            upgrade_schema(connection)

    def close(self):
        self.engine.dispose()


def upgrade_schema(connection, revision='head'):
    config = Config(attributes={'connection': connection})
    config.set_main_option('script_location', str(Path(__file__).parent / 'migrations'))
    config.set_main_option('recursive_version_locations', 'true')
    command.upgrade(config, revision)
