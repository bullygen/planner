"""Generated rows -> source overrides -> a newly prepared immutable version."""

import json

import pytest

from planner.errors import PlannerError
from .test_collection_parameters import source
from .test_prepared_inputs import preparation, preview, adopt

__all__ = ['preparation']


def prepare(produce, description, code):
    return produce(program=code, extra_files={'aps-project.json': json.dumps(description)},
        binding_expression="{'world': entities[0]['name']}", collections_expression="{'goal-edits': base_goals}")


def test_row_override_reaches_a_new_snapshot_and_preserves_old_code_and_rows(preparation):
    service, project, _, produce = preparation
    description, files = source()
    ws, job = prepare(produce, description, files['prepare.py'])
    assert adopt(service, project, ws, preview(service, project, ws, job))['status'] == 'accepted'
    ws = service.read(project, 'owner', ws['id'])
    args = dict(base_revision=ws['base_revision'], object_name='world', collection_id='goal-edits', row_id='scan-a')
    state = service.parameter_state(project, 'owner', ws['id'], **args)
    row = state['collection']
    assert row['value']['duration_s'] == 20. and row['value']['extra'] == {'kept': True}
    changes = [{'id': 'scan-a', 'base': row['base_hash'], 'value': {**row['value'], 'duration_s': 25.}}]
    payload = dict(version=ws['version'], base_revision=ws['base_revision'], object_name='world',
        values={'goal-edits': changes, 'world-name': 'world-v2'}, request_key='row-edit')
    saved = service.patch_parameters(project, 'owner', ws['id'], **payload)
    assert saved['status'] == 'saved', saved
    assert service.patch_parameters(project, 'owner', ws['id'], **payload) == saved
    assert service.projects.read(project, 'work', 'owner')['project']['items']['world']['data']['goals'][0]['duration_s'] == 20.
    code = service.read_file(project, 'owner', ws['id'], 'prepare.py')['text']
    assert '# User keeps this explanation.' in code and 'def raw_goals():' in code
    assert '# aps:node inspect_world' in code
    declaration = json.loads(service.read_file(project, 'owner', ws['id'], 'aps-project.json')['text'])
    ws, job = prepare(produce, declaration, code.rsplit("\nPath(ctx['outputs']['project']).write_text", 1)[0])
    result = adopt(service, project, ws, preview(service, project, ws, job, 'second-preview'), 'second-adopt')
    assert result['status'] == 'accepted', result
    items = service.projects.read(project, 'work', 'owner')['project']['items']
    assert items['world']['data']['goals'][0]['duration_s'] == 20.
    assert items['world-v2']['data']['goals'][0] == changes[0]['value']
    assert items['world-v2']['data']['goals'][1] == items['world']['data']['goals'][1]
    origin = service.projects.read_preparation(project, 'work', 'owner', object_name='world-v2')
    assert origin['job_id'] == job and origin['parameters']['goal-edits']['value'] == changes
    assert origin['collections']['goal-edits']['role'] == 'prepared-collection-base'
    service.projects.fork(project, result['revision'], 'fork', 'owner')
    assert service.projects.read_preparation(project, 'fork', 'owner', object_name='world-v2')['collections'] == origin['collections']


def test_conflicting_row_edit_is_reported_without_changing_files(preparation):
    service, project, _, produce = preparation
    description, files = source()
    ws, job = prepare(produce, description, files['prepare.py'])
    adopt(service, project, ws, preview(service, project, ws, job))
    ws = service.read(project, 'owner', ws['id'])
    before = service.read_file(project, 'owner', ws['id'], 'prepare.py')['text']
    saved = service.patch_parameters(project, 'owner', ws['id'], version=ws['version'], base_revision=ws['base_revision'],
        object_name='world', values={'goal-edits': [{'id': 'scan-a', 'base': 'a' * 64, 'value': None}]}, request_key='stale-row')
    assert saved['code'] == '0204_COLLECTION_OVERRIDE_CONFLICT', saved
    assert saved['details']['conflicts'][0]['reason'] == 'changed'
    assert service.read(project, 'owner', ws['id'])['version'] == ws['version']
    assert service.read_file(project, 'owner', ws['id'], 'prepare.py')['text'] == before
    with pytest.raises(PlannerError, match='SOURCE_COLLECTION_TARGET'):
        service.parameter_state(project, 'owner', ws['id'], base_revision=ws['base_revision'],
            object_name='world', collection_id='world-name', row_id='scan-a')


def test_generator_cannot_publish_an_unrelated_collection_as_override_output(preparation):
    service, project, _, produce = preparation
    description, files = source()
    code = files['prepare.py'].replace("apply_record_overrides(base_goals, goal_changes(), id_field='id')", "[]")
    ws, job = prepare(produce, description, code)
    with pytest.raises(PlannerError, match='SOURCE_COLLECTION_MISMATCH'):
        preview(service, project, ws, job)
    assert 'world' not in service.projects.read(project, 'work', 'owner')['project']['items']


def test_collection_base_cannot_publish_an_unreadable_artifact(preparation):
    from aps_app.projects.code.preparation.parameters import patch
    from planner.domain.collection_overrides import record_fingerprint
    service, project, _, produce = preparation
    private = service.projects.store.put_artifact(project, b'unpublished collection input')
    description, files = source()
    code = files['prepare.py'].replace("'extra': {'kept': True}", "'extra': " + repr(private.to_dict()))
    # Remove this record in the declared override, so it is absent from entities.
    row = {'id': 'scan-a', 'target_id': 'target', 'duration_s': 20., 'extra': private.to_dict()}
    description, patched, _ = patch(description, {'prepare.py': code},
        {'goal-edits': [{'id': 'scan-a', 'base': record_fingerprint(row), 'value': None}]}, {'world': 'world'})
    ws, job = prepare(produce, description, patched['prepare.py'])
    with pytest.raises(PlannerError, match='PREPARATION_ARTIFACT_FORBIDDEN'):
        preview(service, project, ws, job)
