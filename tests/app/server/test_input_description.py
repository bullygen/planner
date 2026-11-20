"""Authorized immutable input descriptions use the existing read-only MSB task."""

from tests.app.antenna.input_form_cases import custom_network

from .test_project_http import clients as clients  # noqa: PLC0414


def test_description_is_scoped_to_pinned_input_and_does_not_publish_or_compute(clients):
    app, users = clients
    owner = users['owner']
    created = owner.post('/api/v1/projects', json={}).json()
    url = '/api/v1/projects/' + created['project_id']
    revision = created['revision']
    owner.post(url + '/branches', json={'revision': revision, 'branch_id': 'work'}).raise_for_status()
    entity = custom_network(owner.get('/api/catalogue').json())
    accepted = owner.post(url + '/branches/work/configure', json={'base_revision': revision, 'entity': entity})
    assert accepted.status_code == 200, accepted.text
    revision = accepted.json()['revision']
    path = url + '/branches/work/input-description'
    query = {'revision': revision, 'object_name': entity['name']}
    before = owner.get(url + '/branches/work').json()
    response = owner.get(path, params=query)
    assert response.status_code == 200, response.text
    value = response.json()
    assert value['revision'] == revision and value['scientific_validation'] is False
    assert {item['id'] for item in value['objects']} == {'station:my-station', 'station:my-station-1', 'station:my-station-2', 'source:my-source'}
    assert all('identity' not in item for item in value['objects'])
    assert 'state_sources' in value['objects'][0]
    assert app.state.jobs.list() == []
    assert owner.get(url + '/branches/work').json() == before
    assert owner.get(path, params={**query, 'revision': created['revision']}).status_code == 404
    assert users['stranger'].get(path, params=query).status_code == 404
    owner.put(url + '/members/editor', json={'role': 'reader', 'read_paths': ['/items/' + entity['name'] + '/name']}).raise_for_status()
    assert users['editor'].get(path, params=query).status_code == 403
    owner.put(url + '/members/editor', json={'role': 'reader', 'read_paths': ['/items/' + entity['name']]}).raise_for_status()
    assert users['editor'].get(path, params=query).json()['objects'] == value['objects']


def test_large_artifact_is_rejected_before_materialization(clients, monkeypatch):
    app, users = clients
    owner = users['owner']
    created = owner.post('/api/v1/projects', json={}).json()
    project, revision = created['project_id'], created['revision']
    url = '/api/v1/projects/' + project
    owner.post(url + '/branches', json={'revision': revision, 'branch_id': 'work'}).raise_for_status()
    reference = app.state.store.put_artifact(project, b'{"value":"' + b'x' * (5 * 1024**2) + b'"}',
        role='entity-payload:data', media_type='application/json')
    accepted = owner.post(url + '/branches/work/configure', json={'base_revision': revision,
        'entity': {'type': 'DataProduct', 'name': 'large', 'format_id': 'fixture', 'payload_refs': {'data': reference.to_dict()}}})
    assert accepted.status_code == 200, accepted.text
    original = app.state.store.read_artifact
    def reject_payload(project_id, selected):
        assert selected.sha256 != reference.sha256, 'The API must not load the large payload'
        return original(project_id, selected)
    monkeypatch.setattr(app.state.store, 'read_artifact', reject_payload)
    rejected = owner.get(url + '/branches/work/input-description', params={'revision': accepted.json()['revision'], 'object_name': 'large'})
    assert rejected.status_code == 400 and rejected.json()['code'] == 'INPUT_DESCRIPTION_REQUIRES_JOB'
    assert app.state.jobs.list() == []
