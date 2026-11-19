"""Use a fresh local database or a private schema in the bounded test cluster."""

import os
import uuid

import pytest
from aps_app.db.database import Database
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.schema import CreateSchema, DropSchema


@pytest.fixture
def database(tmp_path):
    url = os.environ.get('APS_TEST_DATABASE_URL')
    schema = 'aps_test_' + uuid.uuid4().hex
    control = None
    if url:
        parsed = make_url(url)
        assert parsed.host in (None, '') and str(parsed.query.get('host', '')).startswith('/tmp/aps-postgres-'), \
            'Conformance uses only the explicitly prepared private local cluster'
        control = create_engine(parsed, hide_parameters=True)
        with control.begin() as connection:
            connection.execute(CreateSchema(schema))
        instance = Database(parsed.update_query_dict({'options': '-csearch_path=' + schema}))
    else:
        instance = Database.sqlite(tmp_path / 'queue.sqlite')
    try:
        yield instance
    finally:
        instance.close()
        if control is not None:
            with control.begin() as connection:
                connection.execute(DropSchema(schema, cascade=True))
            control.dispose()
