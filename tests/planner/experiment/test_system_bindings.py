"""Общие состояния, статические ссылки и неизменяемые входы составного опыта."""
from copy import deepcopy

import pytest

from tests.fixtures.observing_system import prepared
from planner.errors import PlannerError
from planner.plugins.experiment.experiment_system import system_product
from planner.plugins.experiment.design.bindings import (
    bind_system,
    read_bound_system,
    restore_model,
)
from planner.storage.local_project_store import digest


def test_one_model_input_is_stored_once_for_all_stations_and_target():
    planner, source, product = prepared()
    before = source.to_dict()
    bound = bind_system(planner,product)
    assert 'assignments' not in bound.data and 'bindings_complete' not in bound.data
    data = read_bound_system(bound,require_complete=True)
    assert len(data['inputs']) == 1 and len(data['assignments']) == 4
    assert data['stateful_inputs'] == [source.name] and not data['reference_inputs']
    assert not data['physical_inputs_checked'] and not data['execution_checked']
    assert source.to_dict() == before
    objects = bound.data['inputs'][source.name]['description']['objects']
    objects.append(deepcopy(objects[0]))
    bound.provenance['binding_hash'] = digest(bound.data)
    with pytest.raises(PlannerError, match='SYSTEM_INPUT_DESCRIPTION_INVALID'):
        read_bound_system(bound)


def test_restore_uses_frozen_input_after_current_project_input_changes():
    planner, source, product = prepared()
    expected = source.to_dict()
    bound = bind_system(planner,product)
    source.snapshot.config['stations'][0]['max_az_speed_deg_s'] = 2.
    snapshot = read_bound_system(planner.materialize(bound))
    restored, _ = restore_model(planner, snapshot, source.name)
    assert restored.to_dict() == expected
    restored.snapshot.config['stations'][0]['max_az_speed_deg_s'] = 3.
    assert restore_model(planner, snapshot, source.name)[0].to_dict() == expected


@pytest.mark.parametrize('failure', ['clock','object','second_state','second_identity','role','input'])
def test_bad_assignments_are_rejected_without_duplicating_state(failure):
    planner, source, product = prepared()
    value = deepcopy(product.data)
    other = source.clone(); other.name = 'second-input'
    planner.project.add_item(other)
    other = planner.project.get_item(other.name)
    if failure == 'clock':
        other.snapshot.horizon_s += 1
        value['model_bindings'][0]['input_ref'] = other.name
    elif failure == 'object': value['model_bindings'][0]['object_id'] = 'absent'
    elif failure == 'second_state':
        value['model_bindings'].append({**value['model_bindings'][0],'input_ref':other.name})
    elif failure == 'second_identity':
        value['components'].append({'id':'duplicate','title':'Дубликат','kind':'antenna','roles':['carrier']})
        value['model_bindings'].append({**value['model_bindings'][0],'component_id':'duplicate'})
    elif failure == 'role': value['model_bindings'][0]['object_id'] = value['model_bindings'][-1]['object_id']
    else: value['model_bindings'][0]['input_ref'] = 'missing'
    with pytest.raises(PlannerError,match='SYSTEM_BINDING_'):
        bind_system(planner,system_product('invalid',value))


def test_static_target_can_be_shared_but_conflicting_coordinates_are_rejected():
    planner, source, product = prepared()
    other = source.clone(); other.name = 'catalogue-copy'
    planner.project.add_item(other)
    other = planner.project.get_item(other.name)
    value = deepcopy(product.data)
    value['model_bindings'].append({**value['model_bindings'][-1],'input_ref':other.name})
    bound = bind_system(planner,system_product('shared-target',value))
    assert 'assignments' not in bound.data and 'bindings_complete' not in bound.data
    data = read_bound_system(bound,require_complete=True)
    assert data['reference_inputs'] == [other.name]
    other.snapshot.config['sources'][0]['ra_rad'] = (other.snapshot.config['sources'][0]['ra_rad'] + .1) % 6.283185307179586
    with pytest.raises(PlannerError,match='SYSTEM_BINDING_IDENTITY_CONFLICT'):
        bind_system(planner,system_product('different-target',value))


def test_missing_roles_and_unclaimed_model_states_remain_explicit():
    planner, source, product = prepared()
    value = deepcopy(product.data)
    value['components'][0]['roles'].append('receiver')
    value['model_bindings'].pop(1)
    bound = bind_system(planner,system_product('partial',value))
    data = read_bound_system(bound)
    assert data['missing_roles']['antenna-0'] == ['receiver']
    assert data['missing_roles']['antenna-1'] == ['carrier']
    assert data['unclaimed_model_objects'][source.name] == ['station:synthetic-1']
    with pytest.raises(PlannerError,match='SYSTEM_BINDINGS_INCOMPLETE'):
        read_bound_system(bound,require_complete=True)
    bound.data['bindings_complete'] = True
    bound.provenance['binding_hash'] = digest(bound.data)
    with pytest.raises(PlannerError,match='SYSTEM_BINDINGS_INCOMPLETE'):
        read_bound_system(bound, require_complete=True)


def test_msb_task_uses_same_binding_and_lazy_payload_is_materialized(tmp_path):
    from planner.storage.local_project_store import ProjectStore
    from planner.storage.payloads import externalize
    planner, source, product = prepared()
    store = ProjectStore(tmp_path)
    store.create(planner.project.name)
    planner.artifact_store = store
    bound = planner.run_task(product,task='bind_experiment_system')
    stored = externalize(bound,store,planner.project.name,threshold_bytes=1)
    assert stored.data['inputs'] == {} and 'inputs' in stored.data['payload_refs']
    snapshot = read_bound_system(planner.materialize(stored))
    restored, _ = restore_model(planner, snapshot, source.name)
    assert restored.to_dict() == source.to_dict()
    report = planner.run_task(stored,task='inspect_system_bindings')
    assert report['bindings_complete'] and not report['execution_checked']


def test_adapter_choice_applies_to_whole_input_independently_of_row_order():
    from planner.runtime.extensions import ApplicationPlugin, SystemInputAdapter
    from planner import MissionPlanner
    from planner.domain import ExperimentIntent
    from planner.plugins.experiment.antenna.system_inputs import describe_antenna_input
    planner,source,product=prepared()
    extra=ApplicationPlugin(name='alternative-description',system_inputs=(SystemInputAdapter(
        'alternative',ExperimentIntent,describe_antenna_input,domains=('antennaarray',)),))
    planner=MissionPlanner(planner.project,plugins=(*planner.registry.application_plugins(),extra))
    value=deepcopy(product.data)
    value['model_bindings'][-1]['adapter']='alternative'
    bound=bind_system(planner,system_product('explicit',value))
    assert read_bound_system(bound)['inputs'][source.name]['description']['adapter']=='alternative'
    value['model_bindings'][0]['adapter']='antenna_input'
    with pytest.raises(PlannerError,match='SYSTEM_BINDING_ADAPTER_CONFLICT'):
        bind_system(planner,system_product('conflict',value))
