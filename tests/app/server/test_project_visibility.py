"""Public access is scoped to one chosen snapshot and to signed-in accounts."""

import json
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import text
from fastapi.testclient import TestClient

from aps_app.adapters.web.api import create_app
from aps_app.db import database
from .test_project_http import clients
from .test_workflow_sources import graph

__all__ = ['clients']


def test_public_read_tracks_only_explicit_publication_and_honors_scoped_members(clients):
    app, users = clients
    owner, stranger, reader = users['owner'], users['stranger'], users['editor']
    created = owner.post('/api/v1/projects', json={'title': 'Антенна'}).raise_for_status().json()
    project, base = created['project_id'], created['revision']
    root = '/api/v1/projects/' + project
    owner.post(root + '/branches', json={'branch_id': 'work', 'revision': base}).raise_for_status()
    accepted = owner.post(root + '/branches/work/configure', json={'base_revision': base, 'entity': graph('diagram')}).raise_for_status().json()['revision']
    private = owner.post(root + '/branches/work/configure', json={'base_revision': accepted,
        'entity': {'name': 'secret-later', 'type': 'DataProduct', 'format_id': 'private', 'data': {'private': 8}}}).raise_for_status().json()['revision']
    view = root + '/published/' + accepted
    assert stranger.get('/api/v1/public-projects').json()['projects'] == []
    assert stranger.get(view).status_code == 404
    change = {'revision': accepted, 'version': 0}
    published = owner.put(root + '/visibility', json=change).raise_for_status().json()
    assert published == owner.put(root + '/visibility', json=change).json() == {'revision': accepted, 'version': 1}
    assert stranger.get('/api/v1/public-projects').json()['projects'] == [{'id': project, 'title': 'Антенна', 'revision': accepted}]
    with TestClient(app) as anonymous:
        assert anonymous.get(view).status_code == anonymous.get('/api/v1/public-projects').status_code == 401
    snapshot = stranger.get(view).raise_for_status().json()
    assert 'diagram' in snapshot['project']['items'] and 'secret-later' not in json.dumps(snapshot)
    source = stranger.get(view, params={'graph': 'diagram'}).raise_for_status().json()
    assert 'PipelineDefinition' in source['source_text'] and 'workspace' not in source
    assert stranger.get(root + '/branches/work').status_code == stranger.get(root + '/published/' + private).status_code == 404
    assert stranger.put(root + '/visibility', json={'revision': private, 'version': 1}).status_code == 404
    owner.put(root + '/members/editor', json={'role': 'reader', 'read_paths': ['/items/diagram/name']}).raise_for_status()
    assert reader.get(view).json()['project'] == {'items': {'diagram': {'name': 'diagram'}}}
    assert reader.get(view, params={'graph':'diagram'}).status_code == 403
    owner.put(root + '/visibility', json={'revision': private, 'version': 1}).raise_for_status()
    assert stranger.get(view).status_code == 404
    assert owner.put(root + '/visibility', json={'revision': None, 'version': 1}).status_code == 409
    owner.put(root + '/visibility', json={'revision': None, 'version': 2}).raise_for_status()
    assert not stranger.get('/api/v1/public-projects').json()['projects']
    assert stranger.get(root + '/published/' + private).status_code == 404


def test_existing_project_migrates_private_and_accountless_view_cannot_publish(tmp_path):
    db = database.Database.sqlite(tmp_path / 'old.sqlite', migrate=False)
    config = Config()
    config.set_main_option('script_location', str(Path(database.__file__).parent / 'migrations'))
    with db.transaction(write=True) as connection:
        config.attributes['connection'] = connection
        command.upgrade(config, '0016_agent_chats')
        connection.execute(text("INSERT INTO service_projects(id,title,owner,event_cursor,ready) VALUES ('old','Старая антенна','u',5,1)"))
        for actor, role, rights in [('u', 'owner', ['read', 'edit', 'fork', 'members']), ('v', 'editor', ['read', 'edit', 'fork'])]:
            connection.execute(text("INSERT INTO project_members(project_id,user_id,policy) VALUES ('old',:id,:policy)"),
                {'id': actor, 'policy': json.dumps({'role': role, 'capabilities': rights, 'read_paths': [''], 'write_paths': ['']})})
    db.migrate()
    with db.transaction() as connection:
        assert connection.execute(text("SELECT title,title_folded,public_revision,visibility_version FROM service_projects WHERE id='old'")).one() == ('Старая антенна', 'старая антенна', None, 0)
        policies = {actor: json.loads(raw) for actor, raw in connection.execute(text("SELECT user_id,policy FROM project_members WHERE project_id='old'"))}
        assert 'fork.project' in policies['u']['capabilities'] and 'fork.project' not in policies['v']['capabilities']
    db.close()
    app = create_app(tmp_path / 'open', authentication_mode='none', allow_insecure_lan=True, allowed_hosts=['testserver'])
    with TestClient(app) as client:
        assert client.get('/api/v1/public-projects').status_code == 401
