"""Одна идентичность при нескольких ролях, корректные носители и связь данных."""
from copy import deepcopy

import pytest
from msb_arch.errors import HandlerError

from tests.fixtures.composition_cases import combined_system
from planner import MissionPlanner
from planner.domain import DataProduct, MissionProject
from planner.errors import PlannerError
from planner.plugins.experiment.experiment_system import (
    read_system,
    system_product,
    system_view,
    validate_system,
)
from planner.plugins.experiment.composition import compose_experiment


def test_joint_composition_preserves_one_ground_identity_and_distinct_receiver():
    value = combined_system()
    before = deepcopy(value)
    view = system_view(value)
    assert view['structure_valid'] and not view['execution_checked']
    assert view['owners']['ground-rx'] == 'ground'
    assert view['usage']['ground'] == {'observations':['vlbi'],'transmissions':[],'receptions':['send-a']}
    assert view['usage']['delivery']['receptions'] == ['send-b']
    assert view['usage']['delivery']['observations'] == []
    assert value == before


def test_both_spacecraft_can_use_same_named_ground_object_without_duplicate():
    value = combined_system()
    value['connections'][1]['receiver_id'] = 'ground'
    view = system_view(value)
    assert view['usage']['ground']['receptions'] == ['send-a','send-b']
    assert view['usage']['ground']['observations'] == ['vlbi']
    assert sum(row['id']=='ground' for row in value['components']) == 1


@pytest.mark.parametrize('failure', ['duplicate','missing','wrong_role','two_hosts','cycle','pose','pose_overflow','foreign_data','unknown_observation','window','utc','before_data'])
def test_invalid_physical_relationships_are_rejected(failure):
    value = combined_system()
    if failure == 'duplicate': value['components'].append(deepcopy(value['components'][0]))
    elif failure == 'missing': value['mounts'][0]['carrier_id'] = 'absent'
    elif failure == 'wrong_role': value['connections'][0]['receiver_id'] = 'source'
    elif failure == 'two_hosts': value['mounts'].append({**value['mounts'][0],'carrier_id':'sc-b'})
    elif failure == 'cycle':
        for row in value['components'][2:4]: row['roles'].append('carrier')
        value['mounts'][0]['carrier_id'] = 'rx-b'
        value['mounts'][1]['carrier_id'] = 'rx-a'
    elif failure == 'pose': value['mounts'][0]['quaternion_wxyz'] = [2.,0.,0.,0.]
    elif failure == 'pose_overflow': value['mounts'][0]['quaternion_wxyz'] = [10**1000,0.,0.,0.]
    elif failure == 'foreign_data': value['transfers'][0]['instrument_ids'] = ['rx-b']
    elif failure == 'unknown_observation': value['transfers'][0]['observation_ids'] = ['absent']
    elif failure == 'window': value['observations'][0]['window_s'] = [0.,20.]
    elif failure == 'before_data':
        value['transfers'][0]['window_s'] = [0.,50.]
        value['transfers'][0]['deadline_s'] = 50.
    else: value['epoch_utc'] = '2026-01-01T00:00:00'
    with pytest.raises(PlannerError, match='EXPERIMENT_SYSTEM_INVALID'):
        validate_system(value)


def test_composition_product_roundtrip_is_independent_and_does_not_trust_input_schema():
    value = combined_system()
    args = {key: item for key,item in value.items() if key != 'schema_version'}
    product = compose_experiment('system', **args)
    restored = DataProduct.from_dict(product.to_dict())
    assert read_system(restored) == value
    value['components'][0]['title'] = 'changed outside'
    assert read_system(product)['components'][0]['title'] == 'Аппарат А'
    raw = product.to_dict()
    raw['data_schema'] = {}
    raw['data']['mounts'][0]['carrier_id'] = 'absent'
    with pytest.raises(PlannerError, match='EXPERIMENT_SYSTEM_INVALID'):
        read_system(DataProduct.from_dict(raw))


def test_common_configure_validates_semantics_and_readonly_view_does_not_create_runs():
    project = MissionProject(name='composed-project')
    planner = MissionPlanner(project)
    source = system_product('input', combined_system()).to_dict()
    source['provenance']['input_form'] = 'experiment_system'
    before = deepcopy(source)
    saved = planner.configure(project, entity=source)
    count = len(project.get_items())
    view = planner.run_task(saved, task='inspect_experiment_system')
    assert view['structure_valid'] and not view['execution_checked'] and not view['model_inputs_checked']
    assert len(project.get_items()) == count
    assert source == before
    changed = deepcopy(source)
    changed['name'] = 'invalid-version'
    changed['data']['connections'][0]['receiver_id'] = 'source'
    with pytest.raises(HandlerError, match='EXPERIMENT_SYSTEM_INVALID'):
        planner.configure(project, entity=changed)
    assert len(project.get_items()) == count


def test_reference_presence_is_reported_without_claiming_model_compatibility():
    value = combined_system()
    value['components'][0]['input_ref'] = 'missing-orbit-model'
    value['workflow_ref'] = 'not-a-pipeline'
    project = MissionProject(name='binding-status')
    product = system_product('system', value)
    project.add_item(product)
    planner = MissionPlanner(project)
    view = planner.run_task(product, task='inspect_experiment_system')
    assert all(not ref['present'] for ref in view['project_references'])
    assert not view['model_inputs_checked'] and not view['execution_checked']


def test_inspect_validates_each_stored_composition_once():
    from unittest.mock import patch
    from planner.plugins.experiment import experiment_system

    system = system_product('shared', combined_system())
    with MissionPlanner(MissionProject(name='inspection')) as planner:
        with patch.object(experiment_system, 'validate_system', wraps=validate_system) as check:
            assert planner.run_task(system, task='inspect_experiment_system')['structure_valid']
            assert check.call_count == 1
