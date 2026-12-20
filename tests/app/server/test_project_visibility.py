"""Public access is scoped to one chosen snapshot and to signed-in accounts."""

import json

from fastapi.testclient import TestClient

from aps_app.adapters.web.api import create_app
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


def test_public_catalogue_requires_account(tmp_path):
    app = create_app(tmp_path / 'app', allow_insecure_lan=True, allowed_hosts=['testserver'])
    with TestClient(app) as client:
        assert client.get('/api/v1/public-projects').status_code == 401
