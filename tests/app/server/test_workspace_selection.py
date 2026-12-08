"""The IDE shares a range in a particular Git blob, independently of editor drafts."""

from copy import deepcopy

import pytest

from aps_app.code.managed import source_hash
from planner.errors import PlannerError
from .test_workspaces import workspace

__all__ = ['workspace']


def test_explicit_range_is_private_immutable_and_idempotent(workspace):
    service, project, ws = workspace
    file = 'notes.txt'
    contents = 'α😀z\r\nlast\n'
    def share(key, **changes):
        return service.share_selection(project, 'owner', ws['id'], **(args | changes), request_key=key)
    saved = service.save(project, 'owner', ws['id'], version=ws['version'], changes={file: contents}, request_key='file')
    args = dict(version=saved['version'], base_revision=ws['base_revision'], path=file, sha256=source_hash(contents),
        selection_range={'start': {'line': 0, 'character': 1}, 'end': {'line': 1, 'character': 0}})
    assert service.selection(project, 'owner', ws['id']) == {'selection': None, 'current': False}
    receipt = share('select')
    assert receipt['status'] == 'shared'
    assert service.selection(project, 'owner', ws['id']) == {'selection': receipt['selection'], 'current': True}
    assert receipt['selection']['position_encoding'] == 'utf-16'
    assert service.read(project, 'owner', ws['id'])['version'] == saved['version']
    for idx, end in enumerate([{'line': 0, 'character': 2}, {'line': 0, 'character': 0},
                               {'line': 0, 'character': 5}, {'line': True, 'character': 0}]):
        invalid = deepcopy(args['selection_range']); invalid['end'] = end
        assert share('invalid-' + str(idx), selection_range=invalid)['code'] == '1188_SELECTION_INVALID'
    assert share('buffer', sha256='0' * 64)['code'] == '1189_SELECTION_STALE'
    next_range = {'start': {'line': 1, 'character': 2}, 'end': {'line': 1, 'character': 2}}
    later = share('cursor', selection_range=next_range)
    assert share('select') == receipt
    assert service.selection(project, 'owner', ws['id'])['selection'] == later['selection']
    service.save(project, 'owner', ws['id'], version=saved['version'], changes={file: 'other'}, request_key='edit')
    assert service.selection(project, 'owner', ws['id']) == {'selection': later['selection'], 'current': False}
    service.projects.set_member(project, 'owner', 'other', role='editor')
    with pytest.raises(PlannerError, match='WORKSPACE_NOT_FOUND'):
        service.selection(project, 'other', ws['id'])


def test_previous_workspace_keeps_git_head_and_has_no_inferred_selection(tmp_path):
    from pathlib import Path

    import aps_app
    from alembic import command
    from alembic.config import Config
    from aps_app.db.database import Database
    from sqlalchemy import text

    database = Database.sqlite(tmp_path / 'previous.sqlite', migrate=False)
    try:
        config = Config()
        config.set_main_option('script_location', str(Path(aps_app.__file__).parent / 'db/migrations'))
        with database.transaction(write=True) as connection:
            config.attributes['connection'] = connection
            command.upgrade(config, '0014_prepared_sources')
            connection.execute(text("INSERT INTO code_workspaces (id,project_id,branch_id,user_id,base_revision,"
                "head_commit,version,graph_name,applied_revision,applied_source_hash,created_at,updated_at) "
                "VALUES ('w','p','work','owner','r','commit',7,'graph','r','hash',1,2)"))
            previous = dict(connection.execute(text('SELECT * FROM code_workspaces')).mappings().one())
        database.migrate()
        with database.transaction() as connection:
            row = dict(connection.execute(text('SELECT * FROM code_workspaces')).mappings().one())
            assert row == previous | {'selection_id': None}
    finally:
        database.close()
