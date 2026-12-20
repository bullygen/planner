"""Explicit generators own independent source scopes and logical output bindings."""

from copy import deepcopy

import pytest

from aps_app.projects.code.project_source import manifest, parse
from aps_app.projects.code.preparation.parameters import parse as parameters, patch
from aps_app.projects.code.preparation.generators import selected, signature
from planner.errors import PlannerError


def source():
    description = {'format_id': 'aps-project-code-2.0', 'entrypoint': 'main.py:main',
        'sections': {'program': {'symbol': 'main.py:run_experiment', 'projection': 'regions',
            'planner_parameter': 'planner', 'project_parameter': 'project', 'inputs': {
                name: {'entity': name, 'prepared': {'generator': name, 'binding': 'world'}} for name in ('left', 'right')}}},
        'generators': {}, 'parameters': {}}
    files = {'main.py': '''def run_experiment(planner, project):
    left = project.get_item('left')
    right = project.get_item('right')
    # aps:region compare v2
    # aps:node left_data
    first = planner.inspect(left, get='data')
    # aps:node right_data
    second = planner.inspect(right, get='data')
    # aps:end compare
    return first, second

def main():
    pass
'''}
    for name, width in [('left', 1.5), ('right', 2.5)]:
        path = name + '.py'
        description['generators'][name] = {'entrypoint': path, 'files': [path], 'parameters': [name + '-name', name + '-width']}
        description['parameters'][name + '-name'] = {'symbol': path + ':build_world', 'targets': [{'binding': 'world', 'path': ['name']}]}
        description['parameters'][name + '-width'] = {'symbol': path + ':build_world', 'unit': 'm', 'targets': [{'binding': 'world', 'path': ['data', 'width_m']}]}
        files[path] = f'''import json, os
from pathlib import Path
from planner.domain import DataProduct
def build_world():
    # aps:parameter {name}-name
    name = {name!r}
    # aps:parameter {name}-width
    width = {width!r}
    return DataProduct(name=name, format_id='owned-world', data={{'width_m': width}})
ctx = json.loads(Path(os.environ['APS_SCRIPT_CONTEXT']).read_text())
entities = [build_world().to_dict()]
'''
    return description, files


def test_distinct_generators_may_use_the_same_logical_output_and_field_paths():
    description, files = source()
    parsed = parse(description, files)
    assert set(parsed.files) == {'main.py', 'left.py', 'right.py'}
    assert parsed.bindings == {'left': 'left', 'right': 'right'}
    assert parameters(description, files)[1]['right-width']['value'] == 2.5
    assert selected(description, 'left.py') == 'left'
    with pytest.raises(PlannerError, match='SOURCE_GENERATOR_INVALID'):
        selected(description, 'main.py')


def test_changes_only_invalidate_the_generators_that_declare_the_dependency():
    description, files = source()
    changed = {**files, 'left.py': files['left.py'].replace('1.5', '1.6'), 'main.py': files['main.py'] + '\ndef analysis():\n    return 42\n'}
    assert signature(description, files, 'left') != signature(description, changed, 'left')
    assert signature(description, files, 'right') == signature(description, changed, 'right')
    for row in description['generators'].values(): row['files'].append('shared.py')
    files['shared.py'] = 'constant = 1\n'
    changed = {**files, 'shared.py': 'constant = 2\n'}
    assert all(signature(description, files, key) != signature(description, changed, key) for key in ('left', 'right'))


def test_parameter_rename_preserves_ownership_and_other_generators():
    description, files = source()
    updated, changed, _ = patch(description, files, {'left-name': 'left-v2'}, {'world': 'left'})
    assert updated['sections']['program']['inputs']['left'] == {'entity': 'left-v2', 'prepared': {'generator': 'left', 'binding': 'world'}}
    assert changed['right.py'] == files['right.py']
    assert "project.get_item('left-v2')" in changed['main.py']


def test_graph_roundtrip_preserves_generator_ownership_without_changing_builders():
    from aps_app.projects.code.project_source import patch_parsed
    description, files = source()
    parsed = parse(description, files)
    entity = deepcopy(parsed.entity)
    entity['name'] = 'changed-graph'
    entity['steps']['left_data']['attributes']['get'] = 'name'
    updated = patch_parsed(parsed, entity)
    assert updated.manifest['generators'] == description['generators']
    assert updated.manifest['sections']['program']['inputs'] == description['sections']['program']['inputs']
    assert updated.files['left.py'] == files['left.py'] and updated.files['right.py'] == files['right.py']
    assert all(signature(updated.manifest, updated.files, key) == signature(description, files, key) for key in ('left', 'right'))


@pytest.mark.parametrize('change', [
    lambda row: row.update(generators=None),
    lambda row: row['generators']['left'].update(entrypoint='right.py'),
    lambda row: row['generators']['left'].update(files=['../left.py']),
    lambda row: row['generators']['left'].update(parameters=[]),
    lambda row: row['generators']['left'].update(parameters=['unknown']),
    lambda row: row['sections']['program']['inputs']['left']['prepared'].update(generator='unknown'),
    lambda row: row['sections']['program']['inputs']['left'].update(prepared=None),
])
def test_invalid_or_ambiguous_ownership_is_rejected(change):
    description, _ = source()
    change(description)
    with pytest.raises(PlannerError, match='1266_SOURCE_GENERATOR_INVALID|1656_WORKSPACE_PATH_INVALID'): manifest(description)


def test_overlapping_fields_inside_the_same_generator_remain_invalid():
    description, _ = source()
    description['parameters']['duplicate'] = deepcopy(description['parameters']['left-width'])
    description['generators']['left']['parameters'].append('duplicate')
    with pytest.raises(PlannerError, match='SOURCE_PARAMETER_INVALID'): manifest(description)


def test_embedded_generator_invalidation_follows_preparation_code():
    from pathlib import Path
    from aps_app.projects.code.embedded import declaration,replace
    source=(Path(__file__).resolve().parents[3]/'tests/app/fixtures/generators/screen.py').read_text()
    original=declaration(source)[3]
    first=signature(original,{'main.py':source},'screen')
    changed=deepcopy(original)
    changed['sections']['program']['graph_name']='another-graph'
    renamed=replace(source,changed)
    assert signature(changed,{'main.py':renamed},'screen')==first
    assert signature(original,{'main.py':source.replace('center_y_m = 4.0','center_y_m = 3.5')},'screen')!=first


def test_unprepared_generator_requires_its_own_snapshot():
    from aps_app.projects.inputs.bound_inputs import verify_bound_inputs

    description, files = source()
    bindings = parse(description, files).bindings
    with pytest.raises(PlannerError, match='SOURCE_PARAMETER_PREPARATION_REQUIRED') as caught:
        verify_bound_inputs(None, 'private', {'prepared_refs':'{}'}, None, description, files, bindings)
    assert caught.value.details['object_name'] == 'left'
