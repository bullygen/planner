"""Bounded SQLAlchemy transactions for local SQLite and server PostgreSQL."""

from contextlib import contextmanager
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import URL, create_engine, event, text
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
        config = Config()
        config.set_main_option('script_location', str(Path(__file__).parent / 'migrations'))
        with self.transaction(write=True) as connection:
            if self.dialect == 'postgresql':
                connection.execute(text('SELECT pg_advisory_xact_lock(:key)'), {'key': 1095783217})
            config.attributes['connection'] = connection
            command.upgrade(config, 'head')

    def close(self):
        self.engine.dispose()
