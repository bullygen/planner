"""Upgrade each supported starting point without reinterpreting saved application state."""

from contextlib import closing

import pytest
from aps_app.db.database import Database, upgrade_schema
from sqlalchemy import MetaData, Table, select


@pytest.mark.parametrize('version, rows, additions', [
    ('0010_workspaces', {
        'resource_pools': dict(id='existing', revision=7, enabled=True, kinds='["worker"]', environments='null',
                               capacity='{"cpu_count": 1, "rss_bytes": 1024, "max_jobs": 1}'),
    }, {'resource_pools': dict(executor='process')}),
    ('0011_pool_executor', {
        'project_branches': dict(project_id='p', id='b', head_revision='r', owner='owner', protected=False),
        'project_drafts': dict(id='d', project_id='p', branch_id='b', user_id='owner', base_revision='r',
                               payload='user-text', status='conflict'),
    }, {'project_branches': dict(base_revision=None, request_key=None),
        'project_drafts': dict(request_key=None, request_hash=None, response=None)}),
    ('0012_revision_receipts', {
        'accounts': dict(id='u', username='legacy', password_hash='unused-fixture-hash', role='viewer',
                         active=True, deleted=False, created=10, auth_epoch=3),
        'service_projects': dict(id='p', title='Legacy', owner='u', event_cursor=0, ready=True),
        'auth_tokens': dict(id='t', token_hash='digest', account_id='u', auth_epoch=3, project_id='p',
                            scopes='["read"]', audience='aps-api-v1', created=10, expires=20, revoked=False),
    }, {'auth_tokens': dict(parent_session_hash=None)}),
    ('0013_ide_parent_session', {
        'experiment_revisions': dict(project_id='project', id='old', author='owner', snapshot_ref='original snapshot',
                                     source_refs='original source', fingerprint='fingerprint', created_at='2026-11-20'),
    }, {'experiment_revisions': dict(prepared_refs='{}', model_inputs_ref=None)}),
    ('0014_prepared_sources', {
        'code_workspaces': dict(id='w', project_id='p', branch_id='work', user_id='owner', base_revision='r',
                                head_commit='commit', version=7, graph_name='graph', applied_revision='r',
                                applied_source_hash='hash', created_at=1, updated_at=2),
    }, {'code_workspaces': dict(selection_id=None)}),
], ids=['pool', 'draft', 'token', 'revision', 'workspace'])
def test_migration_preserves_rows_and_sets_defaults(tmp_path, version, rows, additions):
    with closing(Database.sqlite(tmp_path / 'previous.sqlite', migrate=False)) as database:
        expected = {}
        with database.transaction(write=True) as connection:
            upgrade_schema(connection, version)
            for name, values in rows.items():
                table = Table(name, MetaData(), autoload_with=connection)
                connection.execute(table.insert(), values)
                if name in additions:
                    previous = dict(connection.execute(select(table)).mappings().one())
                    assert previous.keys().isdisjoint(additions[name])
                    expected[name] = previous | additions[name]
        database.migrate()
        with database.transaction() as connection:
            for name, row in expected.items():
                table = Table(name, MetaData(), autoload_with=connection)
                assert connection.execute(select(table)).mappings().one() == row
