"""Owned Python literals are editable; generator code stays opaque and unexecuted."""

from copy import deepcopy

import pytest

from aps_app.projects.code.preparation.parameters import parse, patch, public, verify_snapshot
from aps_app.projects.code.project_source import parse as parse_program
from planner.errors import PlannerError


def source():
    text = '''# User-owned project.
def build_world():
    # aps:parameter world-name
    name = 'world'
    # aps:parameter width
    width = 1.5  # measured width, m
    # aps:parameter goals
    goals = [{'id': 'scan-1', 'duration_s': 20}]  # stable row ID
    return arbitrary_user_builder(name, width, goals)

def run_experiment(planner, project):
    world = project.get_item('world')  # declared input
    # aps:region inspect v2
    # aps:node inspect_world
    result = planner.inspect(world, get='data')
    # aps:end inspect
    return my_analysis(result)

def main():
    raise RuntimeError('Must not execute during parsing')
'''
    description = {'format_id': 'aps-project-code-2.0', 'entrypoint': 'main.py:main', 'sections': {
        'world': {'symbol': 'main.py:build_world', 'projection': 'snapshot'},
        'program': {'symbol': 'main.py:run_experiment', 'projection': 'regions', 'planner_parameter': 'planner',
            'project_parameter': 'project', 'inputs': {'world': {'entity': 'world'}}}},
        'parameters': {
            'world-name': {'symbol': 'main.py:build_world', 'title': 'Версия мира', 'targets': [{'binding': 'world', 'path': ['name']}]},
            'width': {'symbol': 'main.py:build_world', 'unit': 'm', 'targets': [{'binding': 'world', 'path': ['data', 'width_m']}]},
            'goals': {'symbol': 'main.py:build_world', 'targets': [{'binding': 'world', 'path': ['data', 'goals']}]},
        }}
    return description, {'main.py': text}


def test_literal_parameters_have_stable_ids_and_precise_source_ranges():
    description, files = source()
    files['main.py'] = files['main.py'].replace('width =', 'renamed_width =')
    _, entries = parse(description, files)
    assert entries['width']['variable'] == 'renamed_width' and entries['width']['value'] == 1.5
    assert entries['width']['source_map']['path'] == 'main.py'
    assert entries['width']['source_map']['start'] == [6, 20]
    assert not any(key.startswith('_') for key in public(entries)['width'])


def test_patch_updates_declared_input_name_and_keeps_comments_and_opaque_functions():
    description, files = source()
    files['main.py'] = files['main.py'].replace('    # aps:end inspect', """    # aps:node second_read
    metadata = planner.inspect(obj=project.get_item('world'), get='name')
    # aps:end inspect""")
    original = files.copy()
    changed, updated, entries = patch(description, files,
        {'world-name': 'world-v2', 'width': 2.5, 'goals': [{'id': 'scan-1', 'duration_s': 25}]}, {'world': 'world'})
    assert "name = 'world-v2'" in updated['main.py']
    assert 'width = 2.5  # measured width, m' in updated['main.py']
    assert "project.get_item('world-v2')  # declared input" in updated['main.py']
    assert "obj=project.get_item('world-v2')" in updated['main.py']
    assert 'arbitrary_user_builder' in updated['main.py'] and "raise RuntimeError('Must not execute during parsing')" in updated['main.py']
    assert changed['sections']['program']['inputs']['world']['entity'] == 'world-v2'
    assert parse_program(changed, updated).bindings == {'world': 'world-v2'}
    assert entries['goals']['value'][0]['id'] == 'scan-1'
    assert files == original
    again, second, _ = patch(changed, updated, {'world-name': 'world-v3'}, {'world': 'world'})
    assert again['sections']['program']['inputs']['world']['entity'] == 'world-v3'
    assert "project.get_item('world-v3')" in second['main.py']


@pytest.mark.parametrize('change', [
    lambda text: text.replace('width = 1.5', 'width = compute_width()'),
    lambda text: text.replace('    return arbitrary_user_builder', '    width = 2.0\n    return arbitrary_user_builder'),
    lambda text: text.replace('# aps:parameter width', '# aps:parameter other'),
])
def test_ambiguous_or_computed_parameters_are_not_faked_as_literals(change):
    description, files = source(); files['main.py'] = change(files['main.py'])
    with pytest.raises(PlannerError, match='1270_SOURCE_GRAMMAR|1289_SOURCE_PARAMETER_INVALID'): parse(description, files)


def test_prepared_values_must_match_the_explicit_source_contract():
    description, files = source(); _, entries = parse(description, files)
    world = {'name': 'world', 'data': {'width_m': 1.5, 'goals': [{'id': 'scan-1', 'duration_s': 20}]}}
    verify_snapshot(entries, [world], {'world': 'world'})
    changed = deepcopy(world); changed['data']['width_m'] = 99
    with pytest.raises(PlannerError, match='SOURCE_PARAMETER_MISMATCH'):
        verify_snapshot(entries, [changed], {'world': 'world'})
    with pytest.raises(PlannerError, match='SOURCE_PARAMETER_TARGET'):
        verify_snapshot(entries, [world], {})


def test_overlapping_field_ownership_is_rejected():
    description, files = source()
    description['parameters']['width']['targets'][0]['path'] = ['data']
    with pytest.raises(PlannerError, match='SOURCE_PARAMETER_INVALID'): parse(description, files)


def test_parameter_targets_follow_named_records_after_reordering():
    from planner.program_source import resolve_parameter_target

    contract, files = source()
    contract['parameters'] = {'width': {**contract['parameters']['width'], 'targets': [
        {'binding':'world', 'path':['data','parameters',{'parameter_id':'width'},'value']}]}}
    _, entries = parse(contract, files)
    data = {'name':'world', 'data':{'parameters':[{'parameter_id':'height', 'value':9},
                                                  {'parameter_id':'width', 'value':1.5}]}}
    verify_snapshot(entries, [data], {'world':'world'})
    path = contract['parameters']['width']['targets'][0]['path']
    assert resolve_parameter_target(data, path) == (['data', 'parameters', 1, 'value'], 1.5)
    data['data']['parameters'].reverse()
    assert resolve_parameter_target(data, path) == (['data', 'parameters', 0, 'value'], 1.5)
    assert resolve_parameter_target(data, ['data', 'parameters', 1, 'value'])[1] == 9
    with pytest.raises(PlannerError, match='SOURCE_PARAMETER_TARGET'):
        resolve_parameter_target({'rows': [{}]}, ['rows', {'missing': None}])
    verify_snapshot(entries, [data], {'world':'world'})
    data['data']['parameters'].append({'parameter_id':'width', 'value':1.5})
    with pytest.raises(PlannerError, match='SOURCE_PARAMETER_TARGET'):
        verify_snapshot(entries, [data], {'world':'world'})


def test_receiver_fields_follow_the_named_records_in_a_copied_snapshot():
    import gzip
    import json
    from pathlib import Path
    from aps_app.projects.code.embedded import declaration, replace

    program = Path(__file__).resolve().parents[3] / 'tests/app/fixtures/generators/receiver.py'
    source = program.read_text()
    description = declaration(source)[3]
    _, fields = parse(description, {'main.py': source})
    bundle = program.parents[4] / 'tests/app/fixtures/benchmarks/S02.json.gz'
    with gzip.open(bundle) as stream:
        products = json.load(stream)['project']['items']
    model, world = products['spacecraft-demo'], products['radiometer-world']
    model['snapshot']['config']['science']['radiometer']['parameter_registry']['parameters'].reverse()
    world['data']['components'].reverse()
    selected = {name: fields[name] for name in ('receiver-sefd', 'receiver-title')}
    verify_snapshot(selected, products.values(), {'physical': model['name'], 'world': world['name']})
    assert replace(source, description) == source


def test_project_program_reads_public_parameter_descriptors_without_running_the_file():
    from aps_app.projects.code.embedded import declaration

    program = """raise RuntimeError('do not run this file')
PROJECT_CODE = project_program('spectrum', inputs='world', generator='receiver', parameters={
    'sensitivity': radiometer_sefd('instrument_setup', model='telescope'),
})
"""
    manifest = declaration(program)[3]
    target, = manifest['parameters']['sensitivity']['targets']
    assert target['binding'] == 'telescope'
    assert target['path'][-2:] == [{'parameter_id': 'sefd'}, 'value']
