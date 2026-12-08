"""Prepared snapshots must follow changes to the user's generator, not only literals."""

import json

import pytest

from aps_app.adapters.web.api import check_server_input_paths
from planner.errors import PlannerError
from .test_parameter_preparation import program
from .test_prepared_inputs import preparation, preview, adopt

__all__ = ['preparation']


@pytest.mark.parametrize('with_parameters', [True, False])
def test_changed_free_generator_cannot_validate_against_its_previous_snapshot(preparation, with_parameters):
    service, project, _, produce = preparation
    description, code = program()
    if not with_parameters:
        description.pop('parameters')
    ws, job = produce(program=code, extra_files={'aps-project.json': json.dumps(description)},
        binding_expression="{'world': entities[0]['name']}")
    accepted = adopt(service, project, ws, preview(service, project, ws, job))
    assert accepted['status'] == 'accepted'
    ws = service.read(project, 'owner', ws['id'])
    text = service.read_file(project, 'owner', ws['id'], 'prepare.py')['text']
    changed = text.replace("'width_m': width,", "'width_m': width, 'geometry': width * 3,")
    assert changed != text
    saved = service.save(project, 'owner', ws['id'], version=ws['version'],
        changes={'prepare.py': changed}, request_key='change-free-generator')
    with pytest.raises(PlannerError, match='SOURCE_PREPARATION_STALE'):
        service.validate(project, 'owner', ws['id'], version=saved['version'], base_revision=accepted['revision'],
            bindings={}, source_guard=check_server_input_paths)
    refused = service.apply(project, 'owner', ws['id'], version=saved['version'], base_revision=accepted['revision'],
        graph_name='stale-generator', bindings={}, request_key='apply-stale-generator', source_guard=check_server_input_paths)
    assert refused['status'] == 'invalid' and refused['code'] == '1295_SOURCE_PREPARATION_STALE', refused
    assert service.projects.read(project, 'work', 'owner')['revision'] == accepted['revision']
    assert service.read_file(project, 'owner', ws['id'], 'prepare.py')['text'] == changed
    if with_parameters:
        current = service.read(project, 'owner', ws['id'])
        renamed = service.patch_parameters(project, 'owner', ws['id'], version=current['version'],
            base_revision=accepted['revision'], object_name='world', values={'world-name': 'world-v2'}, request_key='new-world-version')
        assert renamed['status'] == 'saved', renamed
        current_code = service.read_file(project, 'owner', ws['id'], 'prepare.py')['text']
        current_manifest = service.read_file(project, 'owner', ws['id'], 'aps-project.json')['text']
        prefix = current_code.rsplit("\nPath(ctx['outputs']['project']).write_text", 1)[0]
        ws, next_job = produce(program=prefix, extra_files={'aps-project.json': current_manifest},
            binding_expression="{'world': entities[0]['name']}")
        next_revision = adopt(service, project, ws, preview(service, project, ws, next_job, 'new-preview'), 'new-adoption')
        assert next_revision['status'] == 'accepted', next_revision
        current = service.read(project, 'owner', ws['id'])
        assert service.validate(project, 'owner', ws['id'], version=current['version'], base_revision=next_revision['revision'],
            bindings={}, source_guard=check_server_input_paths)['status'] == 'valid'
        items = service.projects.read(project, 'work', 'owner')['project']['items']
        assert 'geometry' not in items['world']['data']
        assert items['world-v2']['data']['geometry'] == 4.5


def test_owned_graph_edit_uses_the_existing_preparation(preparation):
    service, project, _, produce = preparation
    description, code = program()
    ws, job = produce(program=code, extra_files={'aps-project.json': json.dumps(description)},
        binding_expression="{'world': entities[0]['name']}")
    accepted = adopt(service, project, ws, preview(service, project, ws, job))
    ws = service.read(project, 'owner', ws['id'])
    text = service.read_file(project, 'owner', ws['id'], 'prepare.py')['text']
    saved = service.save(project, 'owner', ws['id'], version=ws['version'],
        changes={'prepare.py': text.replace("get='data'", "get='name'")}, request_key='edit-graph')
    result = service.apply(project, 'owner', ws['id'], version=saved['version'], base_revision=accepted['revision'],
        graph_name='new-graph', bindings={}, request_key='apply-graph', source_guard=check_server_input_paths)
    assert result['status'] == 'accepted', result
    origin = service.projects.read_preparation(project, 'work', 'owner', object_name='world')
    assert origin['job_id'] == job


@pytest.mark.parametrize('declared', [True, False])
def test_helper_module_must_be_declared_and_changes_require_new_preparation(preparation, declared):
    service, project, _, produce = preparation
    description, code = program()
    if declared:
        description['dependencies'] = ['geometry.py']
    helper = 'def geometry(width):\n    return width * 2\n'
    code = 'from geometry import geometry\n' + code.replace("'width_m': width,", "'width_m': width, 'geometry': geometry(width),")
    ws, job = produce(program=code, extra_files={'aps-project.json': json.dumps(description), 'geometry.py': helper},
        binding_expression="{'world': entities[0]['name']}")
    if not declared:
        with pytest.raises(PlannerError, match='SOURCE_PREPARATION_DEPENDENCY'):
            preview(service, project, ws, job)
        return
    accepted = adopt(service, project, ws, preview(service, project, ws, job))
    assert accepted['status'] == 'accepted'
    ws = service.read(project, 'owner', ws['id'])
    saved = service.save(project, 'owner', ws['id'], version=ws['version'],
        changes={'geometry.py': helper.replace('* 2', '* 3')}, request_key='edit-helper')
    with pytest.raises(PlannerError, match='SOURCE_PREPARATION_STALE'):
        service.validate(project, 'owner', ws['id'], version=saved['version'], base_revision=accepted['revision'],
            bindings={}, source_guard=check_server_input_paths)
