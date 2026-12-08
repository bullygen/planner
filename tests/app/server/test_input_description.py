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


def test_description_lists_stations_without_opening_the_scientific_input_file(clients, monkeypatch):
    app, users = clients
    owner = users['owner']
    created = owner.post('/api/v1/projects', json={}).json()
    project, revision = created['project_id'], created['revision']
    base = '/api/v1/projects/' + project + '/branches'
    owner.post(base, json={'revision': revision, 'branch_id':'work'}).raise_for_status()
    reference = app.state.store.put_artifact(project, bytes(5 * 1024**2), role='project-input')
    entity = custom_network(owner.get('/api/catalogue').json())
    entity['scenario']['config']['science'] = {'delay_model': {'file_refs': {'ephemeris': reference.to_dict()}}}
    accepted = owner.post(base + '/work/configure', json={'base_revision': revision, 'entity':entity})
    accepted.raise_for_status()
    original = app.state.store.read_artifact
    def read_small(project_id, ref):
        assert ref.sha256 != reference.sha256, 'The station catalogue does not need the ephemeris'
        return original(project_id, ref)
    monkeypatch.setattr(app.state.store, 'read_artifact', read_small)
    response = owner.get(base + '/work/input-description', params={'revision':accepted.json()['revision'],'object_name':entity['name']})
    assert response.status_code == 200, response.text
    assert any('carrier' in obj['roles'] for obj in response.json()['objects'])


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
    assert rejected.status_code == 400 and rejected.json()['code'] == '0504_INPUT_DESCRIPTION_REQUIRES_JOB'
    assert app.state.jobs.list() == []


def test_passport_form_uses_only_declared_values_in_model_units(clients):
    from planner.authoring import spacecraft_parameter_fields
    from planner.plugins.parameters import FORMAT, ParameterRegistry, registry_product
    _, users = clients
    owner = users['owner']
    created = owner.post('/api/v1/projects', json={}).json()
    base = '/api/v1/projects/' + created['project_id'] + '/branches'
    owner.post(base, json={'revision': created['revision'], 'branch_id':'work'}).raise_for_status()
    record = dict(parameter_id='solar.array_area', label='Площадь', quantity='area', unit='cm2', value=75000, parameter_bounds=None,
        source_kind='user_assumption', source_url_or_ref='bench', retrieval_date='2026-12-08',
        calibration_status='not_calibrated', coverage=['unit'], model_assumptions=['учебный замер'])
    registry = ParameterRegistry.from_dict(dict(schema_version=FORMAT, registry_id='solar', configuration_id='unit',
        revision=2, model_fidelity='parameter_only', validity_scope='structural',
        parameters=[record, dict(record, parameter_id='solar.efficiency_bol', label='КПД', quantity='dimensionless', unit='1',
                                 value=None, parameter_bounds=[0,1], unknown_reason='Нет измерения')]))
    entity = registry_product(registry)
    accepted = owner.post(base + '/work/configure', json={'base_revision':created['revision'],'entity':entity.to_dict()})
    accepted.raise_for_status()
    query = {'revision':accepted.json()['revision'],'object_name':entity.name}
    path = base + '/work/passport-fields'
    response = owner.get(path, params=query)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result == spacecraft_parameter_fields(entity)
    assert result['revision'] == 2 and result['configuration_id'] == 'unit'
    assert result['fields'][0]['path'] == ['resources','solar_array','area_m2']
    assert result['fields'][0]['value'] == 7.5 and result['fields'][0]['unit'] == 'm2'
    assert result['fields'][1]['value'] is None
    assert users['stranger'].get(path, params=query).status_code == 404
