"""Accepted code and graph share immutable revisions, ACL and the MSB journal."""

import json

import pytest
from aps_app.code.managed import generate
from aps_app.db.schema import revisions
from aps_app.projects.service import ProjectService
from sqlalchemy import select

from planner.domain import ArtifactRef, EngineProfile, PipelineDefinition
from planner.errors import PlannerError
from planner.storage.local_project_store import ProjectStore


@pytest.fixture
def workspace(database, tmp_path):
    service = ProjectService(database, ProjectStore(tmp_path / 'data'), plugins=())
    created = service.create('owner')
    service.fork(created['project_id'], created['revision'], 'work', 'owner')
    return service, created['project_id'], created['revision']


def graph(name='graph'):
    return PipelineDefinition(name=name, profile=EngineProfile(name='explicit'), steps={
        'stable': {'operation': 'inspect', 'obj': None, 'get': 'name'}}).to_dict()


def test_code_graph_code_revision_preserves_comments_and_source_origin(workspace):
    service, project, revision = workspace
    text = '# Author comment\n' + generate(graph()).text + '\nraise RuntimeError("not executed")\n'
    result = service.configure(project, 'work', 'owner', base_revision=revision,
        entity={'name': 'graph'}, source_text=text, code_edit=True, bindings={})
    assert result['status'] == 'accepted', result
    current = service.read_source(project, 'work', 'owner', object_name='graph')
    assert current['source_text'] == text and current['opaque_ranges']
    new = graph('copy')
    new['steps']['stable']['get'] = 'type'
    changed = service.configure(project, 'work', 'owner', base_revision=result['revision'], entity=new, source_origin='graph')
    assert changed['status'] == 'accepted', changed
    copied = service.read_source(project, 'work', 'owner', object_name='copy')
    assert copied['entity'] == new and copied['source_text'].startswith('# Author comment\n')
    assert copied['source_text'].endswith('raise RuntimeError("not executed")\n')
    assert set(copied['source_map']) == {'stable'}
    assert service.read_source(project, 'work', 'owner', object_name='graph')['source_text'] == text
    assert service.read(project, 'main', 'owner')['revision'] == revision
    events = service.events(project, 'owner')['events']
    assert [event['payload']['source_hash'] for event in events if event['kind'] == 'graph.changed'] == [
        current['source_hash'], copied['source_hash']]
    # Fork and unrelated configurations preserve the accepted sidecar.
    service.fork(project, changed['revision'], 'fork', 'owner')
    assert service.read_source(project, 'fork', 'owner', object_name='copy')['source_text'] == copied['source_text']


def test_invalid_source_and_contract_keep_draft_without_advancing_revision(workspace):
    service, project, revision = workspace
    for source in ('unfinished(', generate(graph()).text.replace("'inspect'", "'unknown_operation'")):
        result = service.configure(project, 'work', 'owner', base_revision=revision,
            entity={'name': 'graph'}, source_text=source, code_edit=True, bindings={})
        assert result['status'] == 'invalid', result
        assert service.read_draft(project, result['draft_id'], 'owner')['payload']['source_text'] == source
        assert service.read(project, 'work', 'owner')['revision'] == revision


def test_conflict_and_acl_do_not_expose_source_or_drop_draft(workspace):
    service, project, revision = workspace
    accepted = service.configure(project, 'work', 'owner', base_revision=revision, entity=graph())
    text = '# private comment\n' + generate(graph('other')).text
    conflict = service.configure(project, 'work', 'owner', base_revision=revision,
        entity={'name': 'other'}, source_text=text, code_edit=True, bindings={})
    assert conflict['status'] == 'conflict'
    assert service.read_draft(project, conflict['draft_id'], 'owner')['payload']['source_text'] == text
    service.set_member(project, 'owner', 'limited', role='editor', read_paths=['/items/graph/name'], write_paths=[])
    with pytest.raises(PlannerError, match='PROJECT_FORBIDDEN'):
        service.read_source(project, 'work', 'limited', object_name='graph')
    assert all(event['kind'] != 'graph.changed' for event in service.events(project, 'limited')['events'])
    assert service.read(project, 'work', 'owner')['revision'] == accepted['revision']


def test_source_corruption_is_detected(workspace):
    service, project, revision = workspace
    accepted = service.configure(project, 'work', 'owner', base_revision=revision, entity=graph())
    with service.database.transaction() as connection:
        row = connection.execute(select(revisions).where(revisions.c.id == accepted['revision'])).mappings().one()
    reference = ArtifactRef.from_dict(json.loads(row['source_refs'])['graph'])
    assert json.loads(service.store.read_artifact(project, reference))['entity'] == graph()
    # The store itself verifies content-addressed bytes; no source is trusted by path.
    location = service.store.project_path(project) / reference.relative_path
    location.write_bytes(b'{}')
    with pytest.raises(PlannerError):
        service.read_source(project, 'work', 'owner', object_name='graph')


def test_publication_failure_rolls_back_graph_and_source_together(workspace, monkeypatch):
    from aps_app.db.schema import branches
    service, project, revision = workspace
    original = service._publish
    def interrupted(*args, **kwargs):
        original(*args, **kwargs)
        raise OSError('injected interruption after CAS and revision insert')
    monkeypatch.setattr(service, '_publish', interrupted)
    with pytest.raises(OSError, match='injected interruption'):
        service.configure(project, 'work', 'owner', base_revision=revision, entity=graph())
    assert service.read(project, 'work', 'owner')['revision'] == revision
    with service.database.transaction() as connection:
        assert len(connection.execute(select(revisions)).all()) == 1
        assert connection.execute(select(branches.c.head_revision).where(branches.c.id == 'work')).scalar_one() == revision


def test_upgrade_keeps_existing_snapshot_and_generates_source_lazily(tmp_path):
    from pathlib import Path

    import aps_app.db.database as database_module
    from alembic import command
    from alembic.config import Config
    from aps_app.db.database import Database
    from sqlalchemy import text
    database = Database.sqlite(tmp_path / 'old.sqlite', migrate=False)
    config = Config()
    config.set_main_option('script_location', str(Path(database_module.__file__).parent / 'migrations'))
    with database.transaction(write=True) as connection:
        config.attributes['connection'] = connection
        command.upgrade(config, '0008_docs')
        connection.execute(text("INSERT INTO experiment_revisions (project_id,id,author,snapshot_ref,fingerprint,created_at) "
                                "VALUES ('old','rev','owner','snapshot','fingerprint','date')"))
    database.migrate()
    with database.transaction() as connection:
        row = connection.execute(select(revisions)).mappings().one()
        assert row['snapshot_ref'] == 'snapshot' and row['fingerprint'] == 'fingerprint'
        assert row['source_refs'] == '{}'
    database.close()
