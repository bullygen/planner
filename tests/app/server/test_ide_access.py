"""IDE handoff uses existing identity, private workspace ACL and revocation."""

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from aps_app.auth.auth import IDE_SESSION_AUDIENCE, IDE_TICKET_AUDIENCE
from aps_app.db.database import Database
from aps_app.db.schema import auth_tokens
from aps_app.workspaces.service import Workspaces
from sqlalchemy import select, text

from planner.errors import PlannerError

from .test_auth_store import PASSWORD, auth, member_context

__all__ = ['auth']


def context(auth):
    store, clock = auth
    actor, login, principal, projects, project = member_context(auth)
    revision = projects.read(project, 'main', actor)['revision']
    projects.fork(project, revision, 'work', actor)
    workspace = Workspaces(projects).create(project, 'work', actor, revision=revision, graph_name='')
    fields = {'project_id': project, 'workspace_id': workspace['id'], 'generation': 1}
    return store, clock, actor, login, principal, projects, fields


def test_one_use_ticket_is_bound_to_workspace_generation_and_separate_audience(auth):
    store, _, actor, _, principal, _, fields = context(auth)
    ticket = store.issue_ide_ticket(principal, **fields)
    for audience in ('aps-api-v1', 'aps-mcp-v1'):
        with pytest.raises(PlannerError, match='TOKEN_AUDIENCE'):
            store.authenticate_token(ticket['token'], audience=audience)
    with pytest.raises(PlannerError, match='AUTH_REQUIRED'):
        store.exchange_ide_ticket(ticket['token'], **(fields | {'generation': 2}))
    session = store.exchange_ide_ticket(ticket['token'], **fields)
    assert store.authenticate_token(session['token'], audience=IDE_SESSION_AUDIENCE)['agent_id'] == f'ide:{fields["workspace_id"]}:1'
    with pytest.raises(PlannerError, match='AUTH_REQUIRED'):
        store.exchange_ide_ticket(ticket['token'], **fields)
    with pytest.raises(PlannerError, match='TOKEN_AUDIENCE'):
        store.authenticate_token(session['token'], audience='aps-api-v1')
    with pytest.raises(PlannerError, match='TOKEN_POLICY_INVALID'):
        store.issue_token(principal, project_id=fields['project_id'], scopes=['read'], audience=IDE_SESSION_AUDIENCE)
    with store.database.transaction() as connection:
        rows = json.dumps([dict(row) for row in connection.execute(select(auth_tokens)).mappings()])
    assert ticket['token'] not in rows and session['token'] not in rows
    assert all('parent_session_hash' not in row for row in store.tokens(actor))


def test_concurrent_exchange_cannot_create_two_editor_sessions(auth):
    store, _, _, _, principal, _, fields = context(auth)
    ticket = store.issue_ide_ticket(principal, **fields)
    def exchange(_):
        try:
            return store.exchange_ide_ticket(ticket['token'], **fields)
        except PlannerError as error:
            return error.code
    with ThreadPoolExecutor(max_workers=2) as executor:
        answers = list(executor.map(exchange, range(2)))
    assert len([row for row in answers if isinstance(row, dict)]) == 1
    assert answers.count('0104_AUTH_REQUIRED') == 1


def test_browser_logout_revokes_ide_access_without_revoking_independent_sdk_token(auth):
    store, _, _, login, principal, _, fields = context(auth)
    sdk = store.issue_token(principal, project_id=fields['project_id'], scopes=['read'])
    extension = store.issue_workspace_token(principal, project_id=fields['project_id'], workspace_id=fields['workspace_id'])
    ticket = store.issue_ide_ticket(principal, **fields)
    session = store.exchange_ide_ticket(ticket['token'], **fields)
    unused = store.issue_ide_ticket(principal, **fields)
    store.logout(login['token'])
    for token, audience in [(session['token'], IDE_SESSION_AUDIENCE), (unused['token'], IDE_TICKET_AUDIENCE)]:
        with pytest.raises(PlannerError, match='AUTH_REQUIRED'):
            store.authenticate_token(token, audience=audience)
    with pytest.raises(PlannerError, match='AUTH_REQUIRED'):
        store.exchange_ide_ticket(unused['token'], **fields)
    with pytest.raises(PlannerError, match='AUTH_REQUIRED'):
        store.issue_ide_ticket(principal, **fields)
    assert store.authenticate_token(sdk['token'], audience='aps-api-v1')['scopes'] == ['read']
    with pytest.raises(PlannerError, match='AUTH_REQUIRED'):
        store.authenticate_token(extension['token'], audience='aps-api-v1')


def test_workspace_owner_full_read_and_current_membership_are_required(auth):
    store, _, owner, _, principal, projects, fields = context(auth)
    actor = store.create_user('editor', PASSWORD, 'viewer')
    projects.set_member(fields['project_id'], owner, actor, role='editor')
    login = store.login('editor', PASSWORD, 'fixture')
    editor = store.authenticate(login['token'])
    with pytest.raises(PlannerError, match='WORKSPACE_NOT_FOUND'):
        store.issue_ide_ticket(editor, **fields)
    source = projects.read(fields['project_id'], 'main', actor)
    projects.fork(fields['project_id'], source['revision'], 'editor', actor)
    workspace = Workspaces(projects).create(fields['project_id'], 'editor', actor, revision=source['revision'], graph_name='')
    own = fields | {'workspace_id': workspace['id']}
    ticket = store.issue_ide_ticket(editor, **own)
    session = store.exchange_ide_ticket(ticket['token'], **own)
    projects.set_member(fields['project_id'], owner, actor, role='editor', read_paths=['/items'], write_paths=['/items'])
    with pytest.raises(PlannerError, match='AUTH_REQUIRED'):
        store.authenticate_token(session['token'], audience=IDE_SESSION_AUDIENCE)
    with pytest.raises(PlannerError, match='PROJECT_FORBIDDEN'):
        store.issue_ide_ticket(editor, **own)


def test_ticket_and_session_have_bounded_expiry(auth):
    store, clock, _, _, principal, _, fields = context(auth)
    ticket = store.issue_ide_ticket(principal, **fields)
    clock[0] += 121
    with pytest.raises(PlannerError, match='AUTH_REQUIRED'):
        store.exchange_ide_ticket(ticket['token'], **fields)
    ticket = store.issue_ide_ticket(principal, **fields)
    session = store.exchange_ide_ticket(ticket['token'], **fields)
    clock[0] += 601
    with pytest.raises(PlannerError, match='AUTH_REQUIRED'):
        store.authenticate_token(session['token'], audience=IDE_SESSION_AUDIENCE)


def test_authenticated_renewal_keeps_existing_websocket_session_identity(auth):
    store, clock, _, _, principal, _, fields = context(auth)
    ticket = store.issue_ide_ticket(principal, **fields)
    session = store.exchange_ide_ticket(ticket['token'], **fields)
    clock[0] += 500
    ticket = store.issue_ide_ticket(principal, **fields)
    renewed = store.exchange_ide_ticket(ticket['token'], existing_token=session['token'], **fields)
    assert renewed['id'] == session['id'] and renewed['token'] == session['token']
    clock[0] += 120
    assert store.authenticate_token(session['token'], audience=IDE_SESSION_AUDIENCE)['project_id'] == fields['project_id']
    store.revoke_workspace_tokens(principal['user_id'], fields['project_id'], fields['workspace_id'])
    with pytest.raises(PlannerError, match='AUTH_REQUIRED'):
        store.authenticate_token(session['token'], audience=IDE_SESSION_AUDIENCE)


def test_migration_preserves_independent_token_rows(tmp_path):
    import aps_app.db.database as implementation
    database = Database.sqlite(tmp_path / 'old.sqlite', migrate=False)
    config = Config()
    config.set_main_option('script_location', str(Path(implementation.__file__).parent / 'migrations'))
    with database.transaction(write=True) as connection:
        config.attributes['connection'] = connection
        command.upgrade(config, '0012_revision_receipts')
        connection.execute(text("INSERT INTO accounts (id,username,password_hash,role,active,deleted,created,auth_epoch) VALUES ('u','legacy','unused-fixture-hash','viewer',1,0,10,3)"))
        connection.execute(text("INSERT INTO service_projects (id,title,owner,event_cursor,ready) VALUES ('p','Legacy','u',0,1)"))
        connection.execute(text("INSERT INTO auth_tokens (id,token_hash,account_id,auth_epoch,project_id,scopes,audience,created,expires,revoked) VALUES ('t','digest','u',3,'p','[\"read\"]','aps-api-v1',10,20,0)"))
    database.migrate()
    with database.transaction() as connection:
        row = connection.execute(select(auth_tokens)).mappings().one()
        assert row['parent_session_hash'] is None and row['token_hash'] == 'digest'
        assert row['auth_epoch'] == 3 and row['audience'] == 'aps-api-v1' and row['revoked'] == 0
    database.close()
