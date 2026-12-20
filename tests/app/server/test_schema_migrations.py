"""Only an empty database or the current APS layout may be opened for writing."""

from contextlib import closing

import pytest
from aps_app.db.database import Database
from planner.errors import PlannerError
from sqlalchemy import inspect


def test_opening_unknown_storage_leaves_other_tables_intact(tmp_path):
    with closing(Database.sqlite(tmp_path / 'other.sqlite', migrate=False)) as database:
        with database.transaction(write=True) as db:
            db.exec_driver_sql('CREATE TABLE other (id INTEGER PRIMARY KEY)')
            db.exec_driver_sql('INSERT INTO other VALUES (7)')
        with pytest.raises(PlannerError, match='METADATA_LAYOUT_INVALID'):
            database.migrate()
        with database.transaction() as db:
            assert inspect(db).get_table_names() == ['other']
            assert db.exec_driver_sql('SELECT id FROM other').scalar_one() == 7


def test_opening_current_storage_preserves_policy_and_checks_revision(tmp_path):
    with closing(Database.sqlite(tmp_path / 'aps.sqlite')) as database:
        with database.transaction(write=True) as db:
            db.exec_driver_sql("UPDATE installation_settings SET value='custom' WHERE name='resource-policy'")
        database.migrate()
        with database.transaction(write=True) as db:
            assert db.exec_driver_sql('SELECT value FROM installation_settings').scalar_one() == 'custom'
            db.exec_driver_sql("UPDATE alembic_version SET version_num='unknown'")
        with pytest.raises(PlannerError, match='METADATA_LAYOUT_INVALID'):
            database.migrate()
