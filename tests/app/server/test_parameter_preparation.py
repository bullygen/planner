"""Source literals -> real script output -> constructor edit -> new generated version."""

import json

import pytest

from planner.errors import PlannerError
from aps_app.adapters.web.api import check_server_input_paths
from .test_prepared_inputs import preparation, preview, adopt
from .test_source_parameters import source

__all__ = ['preparation']


def program():
    description, files = source()
    description['entrypoint'] = description['entrypoint'].replace('main.py:', 'prepare.py:')
    for row in [*description['sections'].values(), *description['parameters'].values()]:
        row['symbol'] = row['symbol'].replace('main.py:', 'prepare.py:')
    code = 'import json, os\nfrom pathlib import Path\nfrom planner.domain import DataProduct\n' + files['main.py']
    code += '''
def arbitrary_user_builder(name, width, goals):
    return DataProduct(name=name, format_id='parameter-world', data={'width_m': width, 'goals': goals})
ctx = json.loads(Path(os.environ['APS_SCRIPT_CONTEXT']).read_text())
entities = [build_world().to_dict()]
'''
    return description, code


def test_constructor_patch_preserves_accepted_world_until_new_preparation(preparation):
    service, project, _, produce = preparation
    description, code = program()
    ws, job = produce(program=code, extra_files={'aps-project.json': json.dumps(description)}, binding_expression="{'world': entities[0]['name']}")
    accepted = adopt(service, project, ws, preview(service, project, ws, job))
    assert accepted['status'] == 'accepted'
    ws = service.read(project, 'owner', ws['id'])
    state = service.parameter_state(project, 'owner', ws['id'], base_revision=ws['base_revision'], object_name='world')
    assert state['parameters']['width']['value'] == 1.5
    kwargs = {'version': ws['version'], 'base_revision': ws['base_revision'], 'object_name': 'world',
              'values': {'width': 2.5}, 'auto_names': True, 'request_key': 'parameters'}
    patched = service.patch_parameters(project, 'owner', ws['id'], **kwargs)
    assert patched['status'] == 'saved' and patched['requires_preparation'], patched
    assert service.patch_parameters(project, 'owner', ws['id'], **kwargs) == patched
    assert service.projects.read(project, 'work', 'owner')['project']['items']['world']['data']['width_m'] == 1.5
    text = service.read_file(project, 'owner', ws['id'], 'prepare.py')['text']
    assert 'width = 2.5  # measured width, m' in text and "project.get_item('world-v2')" in text
    manifest = service.read_file(project, 'owner', ws['id'], 'aps-project.json')['text']
    assert json.loads(manifest)['sections']['program']['inputs']['world']['entity'] == 'world-v2'
    unchanged = service.patch_parameters(project, 'owner', ws['id'], **{
        **kwargs, 'version': patched['version'], 'auto_names': False, 'request_key': 'same-width'})
    assert unchanged['code_commit'] == patched['code_commit']
    assert unchanged['version'] == patched['version'] + 1 and unchanged['requires_preparation']
    # A second owned edit is allowed before computing; unrelated code stays intact.
    patched = service.patch_parameters(project, 'owner', ws['id'], **{**kwargs, 'version': unchanged['version'],
        'values': {'width': 3.0}, 'request_key': 'parameters-2'})
    assert patched['status'] == 'saved', patched
    with pytest.raises(PlannerError, match='SOURCE_PARAMETER_PREPARATION_REQUIRED'):
        service.validate(project, 'owner', ws['id'], version=patched['version'], base_revision=ws['base_revision'],
            bindings={}, source_guard=check_server_input_paths)
    text = service.read_file(project, 'owner', ws['id'], 'prepare.py')['text']
    prefix = text.rsplit("\nPath(ctx['outputs']['project']).write_text", 1)[0]
    ws, job = produce(program=prefix, extra_files={'aps-project.json': manifest}, binding_expression="{'world': entities[0]['name']}")
    result = adopt(service, project, ws, preview(service, project, ws, job, 'second-preview'), 'second-adoption')
    assert result['status'] == 'accepted', result
    current = service.projects.read(project, 'work', 'owner')['project']['items']
    assert current['world']['data']['width_m'] == 1.5 and current['world-v2']['data']['width_m'] == 3.0
    assert current['world-v2']['data']['goals'][0]['id'] == 'scan-1'
    origin = service.projects.read_preparation(project, 'work', 'owner', object_name='world-v2')
    assert origin['parameters']['width']['value'] == 3.0


def test_false_field_binding_is_rejected_even_when_python_job_completed(preparation):
    service, project, _, produce = preparation
    description, code = program()
    code = code.replace("'width_m': width", "'width_m': width + 1")
    ws, job = produce(program=code, extra_files={'aps-project.json': json.dumps(description)}, binding_expression="{'world': entities[0]['name']}")
    with pytest.raises(PlannerError, match='SOURCE_PARAMETER_MISMATCH'):
        preview(service, project, ws, job)


def test_parameterized_graph_does_not_accept_old_world_values_after_literal_edit(preparation):
    service, project, _, produce = preparation
    description, code = program()
    ws, job = produce(program=code, extra_files={'aps-project.json': json.dumps(description)}, binding_expression="{'world': entities[0]['name']}")
    accepted = adopt(service, project, ws, preview(service, project, ws, job))
    ws = service.read(project, 'owner', ws['id'])
    saved = service.patch_parameters(project, 'owner', ws['id'], version=ws['version'], base_revision=accepted['revision'],
        object_name='world', values={'width': 8.0}, request_key='width')
    assert saved['status'] == 'saved'
    with pytest.raises(PlannerError, match='SOURCE_PARAMETER_MISMATCH'):
        service.validate(project, 'owner', ws['id'], version=saved['version'], base_revision=accepted['revision'],
            bindings={}, source_guard=check_server_input_paths)


def test_fork_opens_published_generator_without_reading_another_users_workspace(preparation):
    service, project, _, produce = preparation
    description, code = program()
    ws, job = produce(program=code, extra_files={'aps-project.json': json.dumps(description)}, binding_expression="{'world': entities[0]['name']}")
    accepted = adopt(service, project, ws, preview(service, project, ws, job))
    service.projects.set_member(project, 'owner', 'other', role='editor')
    service.projects.fork(project, accepted['revision'], 'other-work', 'other')
    copy = service.create(project, 'other-work', 'other', revision=accepted['revision'], graph_name='', prepared_object='world')
    assert copy['id'] != ws['id'] and 'aps-project.json' in copy['files']
    state = service.parameter_state(project, 'other', copy['id'], base_revision=accepted['revision'], object_name='world')
    assert state['parameters']['width']['value'] == 1.5
    with pytest.raises(PlannerError, match='WORKSPACE_NOT_FOUND'):
        service.parameter_state(project, 'other', ws['id'], base_revision=accepted['revision'], object_name='world')
