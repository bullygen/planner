"""Literal override code and generated collection evidence must agree."""

from copy import deepcopy

import pytest

from aps_app.projects.code.preparation.parameters import parse, patch, verify_snapshot
from planner.domain.collection_overrides import record_fingerprint
from planner.errors import PlannerError


def source():
    description = {'format_id': 'aps-project-code-2.0', 'entrypoint': 'prepare.py:main', 'sections': {
        'program': {'symbol': 'prepare.py:run_experiment', 'projection': 'regions', 'planner_parameter': 'planner',
            'project_parameter': 'project', 'inputs': {'world': {'entity': 'world', 'prepared': {'generator': 'world', 'binding': 'world'}}}}},
        'generators': {'world': {'entrypoint': 'prepare.py', 'files': ['prepare.py'], 'parameters': ['world-name', 'goal-edits']}},
        'parameters': {
            'world-name': {'symbol': 'prepare.py:build_world', 'targets': [{'binding': 'world', 'path': ['name']}]},
            'goal-edits': {'symbol': 'prepare.py:goal_changes', 'title': 'Переопределения заданий',
                'overrides': {'binding': 'world', 'path': ['data', 'goals'], 'id_field': 'id'}},
        }}
    text = '''import json, os
from pathlib import Path
from planner.domain import DataProduct
from planner.domain.collection_overrides import apply_record_overrides

def raw_goals():
    return [{'id': 'scan-a', 'target_id': 'target', 'duration_s': 20., 'extra': {'kept': True}},
            {'id': 'scan-b', 'target_id': 'target', 'duration_s': 30.}]

def goal_changes():
    # aps:parameter goal-edits
    changes = [
        # User keeps this explanation.
    ]
    return changes

def build_world():
    # aps:parameter world-name
    name = 'world'
    return DataProduct(name=name, format_id='override-world',
        data={'goals': apply_record_overrides(base_goals, goal_changes(), id_field='id')})

def run_experiment(planner, project):
    world = project.get_item('world')
    # aps:region inspect v2
    # aps:node inspect_world
    result = planner.inspect(world, get='data')
    # aps:end inspect
    return result

def main():
    pass

ctx = json.loads(Path(os.environ['APS_SCRIPT_CONTEXT']).read_text())
base_goals = raw_goals()
entities = [build_world().to_dict()]
'''
    return description, {'prepare.py': text}


def test_override_source_and_output_are_checked_against_the_generated_base():
    description, files = source(); _, entries = parse(description, files)
    base = [{'id': 'scan-a', 'duration_s': 20.}]
    entity = {'name': 'world', 'data': {'goals': base}}
    verify_snapshot(entries, [entity], {'world': 'world'}, collections={'goal-edits': base})
    edits = [{'id': 'scan-a', 'base': record_fingerprint(base[0]), 'value': {**base[0], 'duration_s': 25.}}]
    _, updated, _ = patch(description, files, {'goal-edits': edits}, {'world': 'world'})
    _, changed = parse(description, updated)
    with pytest.raises(PlannerError, match='SOURCE_COLLECTION_MISMATCH'):
        verify_snapshot(changed, [entity], {'world': 'world'}, collections={'goal-edits': base})
    with pytest.raises(PlannerError, match='SOURCE_COLLECTION_BASE_REQUIRED'):
        verify_snapshot(changed, [entity], {'world': 'world'})


def test_growing_and_reducing_override_literals_preserves_comments_and_ids():
    description, files = source()
    first = {'id': 'scan-a', 'base': 'a' * 64, 'value': {'id': 'scan-a', 'duration_s': 25.}}
    second = {'id': 'scan-b', 'base': 'b' * 64, 'value': {'id': 'scan-b', 'duration_s': 35.}}
    _, changed, _ = patch(description, files, {'goal-edits': [first]}, {'world': 'world'})
    assert '# User keeps this explanation.' in changed['prepare.py']
    _, extended, _ = patch(description, changed, {'goal-edits': [first, second]}, {'world': 'world'})
    assert '# User keeps this explanation.' in extended['prepare.py']
    _, reduced, _ = patch(description, extended, {'goal-edits': [second]}, {'world': 'world'})
    assert '# User keeps this explanation.' in reduced['prepare.py']
    assert parse(description, reduced)[1]['goal-edits']['value'] == [second]
    assert 'def raw_goals():' in reduced['prepare.py'] and '# aps:node inspect_world' in reduced['prepare.py']
    annotated = files['prepare.py'].replace('changes = [\n        # User keeps this explanation.\n    ]',
        'changes = [\n        ' + repr(first) + ', # belongs to scan-a\n        ' + repr(second) + ', # belongs to scan-b\n    ]')
    _, retained, _ = patch(description, {'prepare.py': annotated}, {'goal-edits': [second]}, {'world': 'world'})
    assert '# belongs to scan-a' in retained['prepare.py']
    assert retained['prepare.py'].index('# belongs to scan-b') > retained['prepare.py'].index('changes = [')


def test_literal_field_and_override_cannot_both_own_the_same_collection():
    description, files = source()
    description['parameters']['another'] = deepcopy(description['parameters']['world-name'])
    description['parameters']['another']['targets'][0]['path'] = ['data', 'goals']
    description['generators']['world']['parameters'].append('another')
    with pytest.raises(PlannerError, match='SOURCE_PARAMETER_INVALID'): parse(description, files)


def test_radiometer_generator_preserves_unselected_scans_and_publishes_their_base(tmp_path):
    import json
    from pathlib import Path
    import runpy

    from aps_app.projects.code.embedded import declaration
    from planner.client.project_inputs import write_prepared_inputs

    tutorial = Path(__file__).resolve().parents[3] / 'tutorials/scenarios/13_single_dish_program.py'
    source_text = tutorial.read_text()
    description = declaration(source_text)[3]
    original = runpy.run_path(str(tutorial))['make_project']()
    physical, world = 'spacecraft-demo', 'radiometer-world'
    bases = original.get_item(world).data['observations']
    scan = next(row for row in bases if row['id'] == 'point-1')
    edit = {'id': scan['id'], 'base': record_fingerprint(scan), 'value': {**scan, 'duration_s': 2.}}
    desc, files, _ = patch(description, {'main.py': source_text}, {
        'world-version':'new-world', 'spacecraft-version':'new-physical', 'receiver-sefd':750., 'scan-edits':[edit]},
        {'physical': physical, 'world': world})
    program = tmp_path/'main.py'
    program.write_text(files['main.py'])
    module = runpy.run_path(str(program))
    project = module['make_project']()
    result = tmp_path/'prepared.json'
    write_prepared_inputs(project, {'outputs': {'project': result}}, {'world':'new-world', 'physical':'new-physical'},
                          collections={'scan-edits': module['make_observations'](project.get_item('new-physical'))})
    snapshot = json.loads(result.read_bytes())
    records = project.get_item('new-world').data['observations']
    assert snapshot['collections']['scan-edits'] == bases
    assert records == [edit['value'] if row['id'] == scan['id'] else row for row in bases]
    assert desc['sections']['goals']['target']['entity'] == 'new-world'
    verify_snapshot(parse(desc, files)[1], snapshot['entities'], snapshot['bindings'], collections=snapshot['collections'])
