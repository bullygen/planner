"""Retries reuse durable outcomes; revocation and CAS remain authoritative."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from aps_app.db.database import Database
from sqlalchemy import text

from planner.errors import PlannerError

from .test_projects import entity, service, workspace

__all__ = ['service']


def test_same_configuration_concurrently_publishes_one_revision(service):
    project, revision = workspace(service)
    def send(_):
        return service.configure(project, 'work', 'owner', base_revision=revision,
                                 entity=entity(), request_key='same-edit')
    with ThreadPoolExecutor(max_workers=2) as executor:
        first, second = executor.map(send, range(2))
    assert first == second and first['status'] == 'accepted'
    later = service.configure(project, 'work', 'owner', base_revision=first['revision'], entity=entity('later'))
    assert send(None) == first
    assert service.read(project, 'work', 'owner')['revision'] == later['revision']
    with pytest.raises(PlannerError, match='IDEMPOTENCY_CONFLICT'):
        service.configure(project, 'work', 'owner', base_revision=revision,
                          entity=entity(value=8), request_key='same-edit')
    assert len([row for row in service.events(project, 'owner')['events'] if row['kind'] == 'revision.changed']) == 2


def test_fork_retry_returns_initial_receipt_after_branch_advances(service):
    project = service.create('owner')
    args = project['project_id'], project['revision'], 'mine', 'owner'
    first = service.fork(*args, request_key='fork-one')
    service.configure(project['project_id'], 'mine', 'owner', base_revision=project['revision'], entity=entity())
    assert service.fork(*args, request_key='fork-one') == first
    with pytest.raises(PlannerError, match='IDEMPOTENCY_CONFLICT'):
        service.fork(project['project_id'], project['revision'], 'another', 'owner', request_key='fork-one')


def test_failed_draft_retry_preserves_text_and_revocation_still_denies(service):
    project, revision = workspace(service)
    service.set_member(project, 'owner', 'editor', role='editor')
    service.fork(project, revision, 'editor', 'editor')
    def send():
        return service.configure(project, 'editor', 'editor', base_revision=revision,
            entity={'type': 'UnknownClass', 'name': 'draft'}, source_text='# user text', request_key='draft-one')
    first = send()
    assert first['status'] == 'invalid' and send() == first
    assert service.read_draft(project, first['draft_id'], 'editor')['payload']['source_text'] == '# user text'
    service.remove_member(project, 'owner', 'editor')
    with pytest.raises(PlannerError, match='PROJECT_NOT_FOUND'):
        send()


def test_crash_after_publish_rolls_back_receipt_and_retry_recovers(service, monkeypatch):
    project, revision = workspace(service)
    def send():
        return service.configure(project, 'work', 'owner', base_revision=revision, entity=entity(), request_key='crash')
    original = service._event
    def crash(*args, **kwargs):
        raise OSError('injected transaction failure')
    monkeypatch.setattr(service, '_event', crash)
    with pytest.raises(OSError, match='injected'):
        send()
    assert service.read(project, 'work', 'owner')['revision'] == revision
    monkeypatch.setattr(service, '_event', original)
    accepted = send()
    assert accepted['status'] == 'accepted' and send() == accepted


def test_migration_retains_previous_branch_and_draft(tmp_path):
    import aps_app.db.database as implementation
    database = Database.sqlite(tmp_path / 'previous.sqlite', migrate=False)
    config = Config()
    config.set_main_option('script_location', str(Path(implementation.__file__).parent / 'migrations'))
    with database.transaction(write=True) as connection:
        config.attributes['connection'] = connection
        command.upgrade(config, '0011_pool_executor')
        connection.execute(text("INSERT INTO project_branches (project_id,id,head_revision,owner,protected) VALUES ('p','b','r','owner',0)"))
        connection.execute(text("INSERT INTO project_drafts (id,project_id,branch_id,user_id,base_revision,payload,status) VALUES ('d','p','b','owner','r','user-text','conflict')"))
    database.migrate()
    with database.transaction() as connection:
        branch = connection.execute(text('SELECT * FROM project_branches')).mappings().one()
        draft = connection.execute(text('SELECT * FROM project_drafts')).mappings().one()
        assert branch['head_revision'] == 'r' and branch['request_key'] is None
        assert draft['payload'] == 'user-text' and draft['status'] == 'conflict' and draft['response'] is None
    database.close()
