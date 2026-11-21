"""Generated records retain identity, unknown fields and atomic preconditions."""

from copy import deepcopy

import pytest

from planner.domain.collection_overrides import apply_record_overrides, record_fingerprint
from planner.errors import PlannerError


def rows():
    return [{'id': 'scan-a', 'target_id': 'source-a', 'duration_s': 20., 'extra': {'user': 'retained'}},
            {'id': 'scan-b', 'target_id': 'source-b', 'duration_s': 30.}]


def test_reordering_and_unrelated_new_records_preserve_the_selected_identity():
    original = rows(); changed = deepcopy(original[0]); changed['duration_s'] = 25.
    edits = [{'id': 'scan-a', 'base': record_fingerprint(original[0]), 'value': changed}]
    generated = [original[1], {'id': 'new', 'value': 7}, original[0]]
    result = apply_record_overrides(generated, edits)
    assert [row['id'] for row in result] == ['scan-b', 'new', 'scan-a']
    assert result[2]['duration_s'] == 25. and result[2]['extra'] == {'user': 'retained'}
    result[2]['extra']['user'] = 'changed later'
    assert original == rows() and edits[0]['value']['extra']['user'] == 'retained'


@pytest.mark.parametrize('change', [
    lambda data: data.pop(0),
    lambda data: data[0].update(target_id='different-source'),
    lambda data: data[0].update(duration_s=20),
])
def test_missing_or_changed_source_rows_conflict_instead_of_reusing_an_edit(change):
    original = rows(); edits = [{'id': 'scan-a', 'base': record_fingerprint(original[0]), 'value': {**original[0], 'duration_s': 25.}}]
    generated = deepcopy(original); change(generated)
    before = deepcopy(generated)
    with pytest.raises(PlannerError, match='COLLECTION_OVERRIDE_CONFLICT'):
        apply_record_overrides(generated, edits)
    assert generated == before


def test_add_remove_and_mapping_collections_keep_their_shape():
    original = {'a': {'name': 'a', 'duration_s': 20.}, 'b': {'name': 'b', 'duration_s': 30.}}
    result = apply_record_overrides(original, [
        {'id': 'a', 'base': record_fingerprint(original['a']), 'value': None},
        {'id': 'c', 'base': None, 'value': {'name': 'c', 'duration_s': 40.}},
    ], id_field='name')
    assert list(result) == ['b', 'c'] and list(original) == ['a', 'b']
    with pytest.raises(PlannerError, match='COLLECTION_OVERRIDE_CONFLICT'):
        apply_record_overrides(original, [{'id': 'a', 'base': None, 'value': {'name': 'a'}}], id_field='name')


@pytest.mark.parametrize('bad', [
    [{'id': 'scan-a', 'base': 'bad', 'value': None}],
    [{'id': 'new', 'base': None, 'value': None}],
    [{'id': 'new', 'base': None, 'value': {'id': 'different'}}],
    [{'id': 'new', 'base': None, 'value': {'id': 'new', 'x': float('nan')}}],
    [{'id': 'new', 'base': None, 'value': {'id': 'new'}}] * 2,
])
def test_invalid_override_contracts_do_not_change_the_input(bad):
    original = rows()
    with pytest.raises(PlannerError): apply_record_overrides(original, bad)
    assert original == rows()


def test_duplicate_generated_ids_are_not_resolved_by_position():
    with pytest.raises(PlannerError, match='COLLECTION_ID_INVALID'):
        apply_record_overrides([{'id': 'same'}, {'id': 'same'}], [])
