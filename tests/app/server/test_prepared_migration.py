"""Preparation metadata is additive and does not reinterpret old source refs."""

from pathlib import Path

import aps_app
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text

from aps_app.db.database import Database


def test_existing_revision_row_keeps_its_bytes_on_prepared_origin_migration(tmp_path):
    database = Database.sqlite(tmp_path / 'previous.sqlite', migrate=False)
    config = Config(); config.set_main_option('script_location', str(Path(aps_app.__file__).parent / 'db/migrations'))
    with database.transaction(write=True) as connection:
        config.attributes['connection'] = connection
        command.upgrade(config, '0013_ide_parent_session')
        assert 'prepared_refs' not in {row['name'] for row in inspect(connection).get_columns('experiment_revisions')}
        connection.execute(text("INSERT INTO experiment_revisions (project_id,id,author,snapshot_ref,source_refs,fingerprint,created_at) VALUES ('project','old','owner','original snapshot','original source','fingerprint','2026-11-20')"))
    database.migrate()
    with database.transaction() as connection:
        row = connection.execute(text('SELECT * FROM experiment_revisions')).mappings().one()
        assert row['snapshot_ref'] == 'original snapshot' and row['source_refs'] == 'original source'
        assert row['fingerprint'] == 'fingerprint' and row['prepared_refs'] == '{}'
    database.close()
