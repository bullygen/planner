"""Metadata comes from declared MSB types; unknown physical context is not invented."""

from typing import Annotated

import pytest
from aps_app.projects.catalogue.connections import compatibility
from planner.catalogue import _schema, catalogue_manifest
from msb_arch import NotNone, Positive, Range

from planner import MissionPlanner
from planner.domain import MissionProject

from .test_project_http import clients as clients  # noqa: PLC0414


def test_constraints_and_model_defaults_are_exported_without_executing_models(monkeypatch):
    assert _schema(Annotated[float, NotNone(), Positive()]) == {'type': 'number', 'exclusiveMinimum': 0}
    assert _schema(Annotated[int, Range(2, 7)]) == {'type': 'integer', 'minimum': 2, 'maximum': 7}
    assert _schema(Annotated[float | None, NotNone()]) == {'anyOf': [{'type': 'number'}]}
    assert _schema(tuple[float, float]) == {'type': 'array', 'items': [{'type': 'number'}, {'type': 'number'}], 'minItems': 2, 'maxItems': 2}
    with MissionPlanner(MissionProject(name='schema-export')) as planner:
        public = planner.get_catalogue()
        monkeypatch.setitem(public['field_descriptions']['TimeWindow'], 'start_s', 'private edit')
        catalogue = catalogue_manifest(planner)
    window = catalogue['types']['TimeWindow']
    assert window['presentation_schema']['required'] == ['end_s', 'start_s']
    assert window['presentation_schema']['properties']['start_s']['minimum'] == 0
    assert 'SI-секунды' in window['field_descriptions']['start_s']
    data = catalogue['types']['DataProduct']
    assert data['configurable'] and data['defaults']['data'] == {}
    assert data['presentation_schema']['required'] == ['format_id']
    assert not window['configurable'] and window['units'] is None


@pytest.mark.parametrize(('source', 'target', 'expected', 'field'), [
    ({'types': ['Child']}, {'types': ['Parent']}, 'COMPATIBLE', None),
    ({'types': ['Parent']}, {'types': ['Child']}, 'UNKNOWN', 'type'),
    ({'types': ['Parent']}, {'types': ['Other']}, 'INCOMPATIBLE', 'type'),
    ({'types': ['object']}, {'types': ['Child']}, 'UNKNOWN', 'type'),
    ({'types': ['Child'], 'unit': 'deg'}, {'types': ['Parent'], 'unit': 'rad'}, 'INCOMPATIBLE', 'unit'),
    ({'types': ['Child']}, {'types': ['Parent'], 'unit': 'Hz'}, 'UNKNOWN', 'unit'),
    ({'types': ['Child'], 'time_scale': 'UTC'}, {'types': ['Parent'], 'time_scale': 'TAI'}, 'INCOMPATIBLE', 'time_scale'),
    ({'types': ['Child'], 'frame': 'ICRS'}, {'types': ['Parent'], 'frame': 'ITRF'}, 'INCOMPATIBLE', 'frame'),
    ({'types': ['Child'], 'formats': ['known', 'other']}, {'types': ['Parent'], 'formats': ['known']}, 'UNKNOWN', 'format'),
    ({'types': ['Child'], 'formats': ['wrong']}, {'types': ['Parent'], 'format_variants': {'Parent': ['required']}}, 'INCOMPATIBLE', 'format'),
    ({'types': ['Child'], 'cardinality': 'many'}, {'types': ['Parent'], 'cardinality': 'one'}, 'INCOMPATIBLE', 'cardinality'),
])
def test_declared_port_compatibility(source, target, expected, field):
    types = {'object': {'lineage': ['object']}, 'Other': {'lineage': ['Other', 'object']}, 'Parent': {'lineage': ['Parent', 'object']},
             'Child': {'lineage': ['Child', 'Parent', 'object']}}
    result = compatibility(source, target, types)
    assert result['status'] == expected and result['scientific_validation'] is False
    if field:
        assert field in [item['field'] for item in result['diagnostics']]
        if expected == 'INCOMPATIBLE':
            symbol = {'type': 'PORT_TYPE_INCOMPATIBLE', 'format': 'PORT_FORMAT_INCOMPATIBLE'}.get(field, 'PORT_CONVERSION_REQUIRED')
            assert result['diagnostics'][0]['code'][5:] == symbol
    else:
        assert result['unreported_context'] == ['unit', 'frame', 'time_scale']


def test_catalogue_http_checks_membership_and_does_not_import_foreign_provider(clients, monkeypatch):
    import importlib

    from aps_app.projects.catalogue.manifest import export_environment

    from .test_environments import declared_planner, reseal
    _, users = clients
    owner = users['owner']
    project = owner.post('/api/v1/projects', json={'title': 'Typed catalogue'}).json()['project_id']
    url = '/api/v1/projects/' + project
    reads = []
    original_catalogue = MissionPlanner.get_catalogue

    def read(planner):
        reads.append(planner.project.name)
        return original_catalogue(planner)

    monkeypatch.setattr(MissionPlanner, 'get_catalogue', read)
    response = owner.get(url + '/runtime-catalogue')
    assert len(reads) == 1
    assert response.status_code == 200, response.text
    value = response.json()
    assert value['catalogue']['types']['DataProduct']['presentation_schema']['required'] == ['format_id']
    assert value['input_forms']['experiment_system']['schema']['properties']['name']['type'] == 'string'
    assert value['budget_max']['cpu_count'] >= 1
    from planner.storage.local_project_store import digest
    assert value['form_schemas']['input:experiment_system']['source_schema_sha256'] == digest(value['input_forms']['experiment_system']['schema'])
    assert value['form_schemas']['operation:inspect']['source_schema_sha256'] == digest(value['catalogue']['operations']['inspect']['contract']['parameters_schema'])
    assert value['form_schemas']['type:DataProduct']['draft']['type'] == 'DataProduct'
    assert users['stranger'].get(url + '/runtime-catalogue').status_code == 404
    assert owner.post(url + '/connections/check', json={'source_operation': [], 'target_operation': 'inspect'}).status_code == 400
    with declared_planner() as planner:
        manifest = export_environment(planner=planner, allow_checkout=True)
    manifest['catalogue']['types']['CatalogueInput']['module'] = 'provider_absent_from_api.module'
    reseal(manifest)
    published = owner.put('/api/admin/environments/typed', json={'manifest': manifest, 'expected_revision': 0})
    assert published.status_code == 200, published.text
    original = importlib.import_module
    def no_foreign_import(name, *args, **kwargs):
        assert not name.startswith('provider_absent_from_api')
        return original(name, *args, **kwargs)
    monkeypatch.setattr(importlib, 'import_module', no_foreign_import)
    checked = owner.post(url + '/connections/check', json={'source_operation': 'inspect',
        'target_operation': 'laboratory__measure', 'environment': {'id': 'typed', 'revision': 1}})
    assert checked.status_code == 200 and checked.json()['status'] == 'UNKNOWN'
    assert {'type', 'unit'} <= {row['field'] for row in checked.json()['diagnostics']}


def test_entity_port_check_uses_pinned_authorized_projection_without_calculation(clients):
    app, users = clients
    owner = users['owner']
    created = owner.post('/api/v1/projects', json={'title': 'Port inputs'}).json()
    url = '/api/v1/projects/' + created['project_id']
    assert owner.post(url + '/branches', json={'revision': created['revision'], 'branch_id': 'work'}).status_code == 200
    revision = created['revision']
    for name in ('visible', 'hidden'):
        saved = owner.post(url + '/branches/work/configure', json={'base_revision': revision,
            'entity': {'type': 'DataProduct', 'name': name, 'format_id': 'user-measurement', 'data': {'value': 4}}})
        assert saved.status_code == 200, saved.text
        revision = saved.json()['revision']
    source = {'branch_id': 'work', 'revision': revision, 'object_name': 'visible'}
    body = {'source_entity': source, 'target_operation': 'inspect'}
    result = owner.post(url + '/connections/check', json=body)
    assert result.status_code == 200 and result.json()['status'] == 'COMPATIBLE'
    assert result.json()['scientific_validation'] is False
    # A missing object at the earlier revision does not borrow the latest type.
    prior = owner.post(url + '/connections/check', json={**body, 'source_entity': {**source, 'revision': created['revision']}})
    assert prior.json()['status'] == 'UNKNOWN'
    incompatible = owner.post(url + '/connections/check', json={**body, 'target_operation': 'schedule'})
    assert incompatible.json()['status'] == 'INCOMPATIBLE'
    assert owner.put(url + '/members/editor', json={'role': 'reader', 'read_paths': ['/items/visible']}).status_code == 200
    editor = users['editor']
    absent = editor.post(url + '/connections/check', json={**body, 'source_entity': {**source, 'object_name': 'absent'}})
    hidden = editor.post(url + '/connections/check', json={**body, 'source_entity': {**source, 'object_name': 'hidden'}})
    assert hidden.json() == absent.json() and hidden.json()['status'] == 'UNKNOWN'
    assert users['stranger'].post(url + '/connections/check', json=body).status_code == 404
    assert owner.post(url + '/connections/check', json={**body, 'source_operation': 'inspect'}).status_code == 400
    assert owner.get(url + '/branches/work').json()['revision'] == revision
    assert app.state.jobs.list() == []
