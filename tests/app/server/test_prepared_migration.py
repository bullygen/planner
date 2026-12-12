"""Preparation metadata is additive and does not reinterpret old source refs."""

from sqlalchemy import inspect, text

from aps_app.db.database import Database, upgrade_schema


def test_existing_revision_row_keeps_its_bytes_on_prepared_origin_migration(tmp_path):
    database = Database.sqlite(tmp_path / 'previous.sqlite', migrate=False)
    with database.transaction(write=True) as connection:
        upgrade_schema(connection, '0013_ide_parent_session')
        assert 'prepared_refs' not in {row['name'] for row in inspect(connection).get_columns('experiment_revisions')}
        connection.execute(text("INSERT INTO experiment_revisions (project_id,id,author,snapshot_ref,source_refs,fingerprint,created_at) VALUES ('project','old','owner','original snapshot','original source','fingerprint','2026-11-20')"))
    database.migrate()
    with database.transaction() as connection:
        row = connection.execute(text('SELECT * FROM experiment_revisions')).mappings().one()
        assert row['snapshot_ref'] == 'original snapshot' and row['source_refs'] == 'original source'
        assert row['model_inputs_ref'] is None
        assert row['fingerprint'] == 'fingerprint' and row['prepared_refs'] == '{}'
    database.close()
