"""Training §18: явные источники на готовых значениях, без физики и обучения."""

from copy import deepcopy
from types import SimpleNamespace as NS

import pytest

from planner.errors import PlannerError
from planner.plugins.training.graph_transformer.data.episodes import episode_record as build_episode
from planner.plugins.training.graph_transformer.metrics.label_sources import (
    add_sources,
    merge_sources,
)

from planner.plugins.training.graph_transformer.metrics.physical_labels import capture, selected_values
from planner.plugins.twin.antenna.antenna_label_sources import sources as antenna_sources
from planner.plugins.twin.label_sources import empty_sources, origin, state_field
from planner.plugins.twin.spacecraft.spacecraft_label_sources import sources as spacecraft_sources
from tests.planner.training.graph_transformer.data.test_training_episode_contract import ready_episode
from tests.planner.training.graph_transformer.data.test_training_evaluation_contract import ready_evaluation


def execution(*, fuel_source='soap_native'):
    state = {'position_km': [1., 2., 3.], 'velocity_km_s': [4., 5., 6.], 'quaternion_wxyz': [1., 0., 0., 0.],
        'angular_velocity_body_rad_s': [.1, .2, .3], 'wheel_momenta_nms': [.5],
        'resources': {'battery_charge_ah': 7., 'storage_used_bytes': [8., 9.], 'temperature_k': 280.,
            'thermal_status': 'lumped_unconfirmed_inputs', 'propellant_kg': 4., 'propellant_source': fuel_source,
            'solar_w': 2., 'solar_illumination_model': 'unshadowed_optimal_tracking',
            'storage_disabled_groups': [5], 'storage_lineage': [[{'start_s': 0., 'end_s': 10., 'bytes': 500.}]]},
        'diagnostic_row': 999}
    config = {'wheel_momentum_limits_nms': [5.], 'orientation': {}}
    return NS(final_state=state, schedule=NS(scenario=NS(config=config)),
        telemetry_units={'rw_1': 'N m s', 'battery_charge_ah': 'A h', 'formatter_power_w': 'W'},
        telemetry=[{'table': 'telemetry', 'rw_1': .5}, {'battery_charge_ah': 7., 'formatter_power_w': 1.,
                    'formatter_power_status': 'configured'}, {'formatter_power_w': 5., 'formatter_power_status': 'authoritative'}],
        metric_units={'minimum_battery_charge_ah': 'A h', 'fuel_used_kg': 'kg', 'total_slew_time_s': 's'},
        provenance={})


@pytest.mark.parametrize('fuel_source,fidelity', [('soap_native', 'initial_mass_minus_native_SOAP_consumption'),
                                                  ('explicit_flow_profile', 'explicit_flow_profile')])
def test_spacecraft_sources_separate_native_resources_and_unconfirmed_models(fuel_source, fidelity):
    result = execution(fuel_source=fuel_source)
    before = deepcopy(result.final_state)
    result.provenance['label_sources'] = spacecraft_sources(result)
    saved = capture(result)
    state = saved['state']
    assert state['position_km[0]']['producer'] == 'SOAP' and state['position_km[0]']['unit'] == 'km'
    assert state['angular_velocity_body_rad_s[0]']['producer'] == 'SOAP'
    assert state['resources.battery_charge_ah']['producer'] == 'spacecraft.resources.electrical'
    assert state['resources.storage_used_bytes[1]']['unit'] == 'byte'
    assert state['resources.temperature_k']['fidelity'] == 'lumped_unconfirmed_inputs'
    assert state['resources.solar_w']['fidelity'] == 'unshadowed_optimal_tracking'
    assert state['resources.propellant_kg']['fidelity'] == fidelity
    assert saved['execution']['fuel_used_kg']['fidelity'] == fidelity
    assert saved['execution']['total_slew_time_s']['fidelity'] == 'scheduled_intervals_of_successful_L3'
    assert saved['telemetry']['coord_x']['quantity'] == 'ephemeris.coord_x'
    assert saved['telemetry']['formatter_power_w']['fidelity'] == 'mixed:["authoritative", "configured"]'
    assert saved['execution']['completed_actions']['producer'] == 'L3.executed_actions'
    labels = {'physical_outcome': result.final_state, 'physical_label_sources': saved}
    values = dict(selected_values(labels))
    assert values['resources.battery_charge_ah'] == 7. and values['resources.storage_used_bytes[1]'] == 9.
    assert not any('lineage' in name or 'disabled_groups' in name or 'diagnostic' in name for name in values)
    assert result.final_state == before


def test_unmodelled_thermal_has_no_label_and_missing_fuel_source_is_not_guessed():
    result = execution(); result.final_state['resources']['temperature_k'] = None
    assert 'resources.temperature_k' not in spacecraft_sources(result)['state']
    del result.final_state['resources']['propellant_source']
    with pytest.raises(PlannerError, match='LABEL_SOURCE_INVALID'):
        spacecraft_sources(result)


def test_antenna_sources_have_no_spacecraft_dependency_and_exact_station_keys():
    result = NS(final_state={'station.with.dot': {'az_deg': 20., 'ready_s': 30., 'long_slew_count': 2,
                       'available': True, 'diagnostic_id': 77}}, telemetry_units={'az_deg': 'deg'},
                metric_units={'total_slew_path_deg': 'deg'}, provenance={})
    result.provenance['label_sources'] = antenna_sources(result)
    saved = capture(result)
    assert saved['state']['station.with.dot.az_deg']['path'] == ['station.with.dot', 'az_deg']
    assert saved['state']['station.with.dot.az_deg']['producer'] == 'antenna.drive'
    assert saved['execution']['total_slew_path_deg']['producer'] == 'antenna.minimum_slew'
    assert 'SOAP' not in str(saved) and 'spacecraft' not in str(saved)


@pytest.mark.parametrize('damage', ['missing', 'path', 'bool', 'nan', 'unit', 'producer', 'shape', 'unit_mismatch'])
def test_invalid_sources_rejected_before_any_learning(damage):
    result = execution()
    result.provenance['label_sources'] = spacecraft_sources(result)
    state = result.provenance['label_sources']['state']
    descriptor = state['resources.battery_charge_ah']
    if damage == 'missing': result.provenance.clear()
    elif damage == 'path': descriptor['path'] = ['absent']
    elif damage == 'bool': result.final_state['resources']['battery_charge_ah'] = True
    elif damage == 'nan': result.final_state['resources']['battery_charge_ah'] = float('nan')
    elif damage == 'unit': descriptor['unit'] = 'fictional_unit'
    elif damage == 'producer': descriptor['producer'] = ''
    elif damage == 'shape': result.provenance['label_sources']['state'] = []
    else: result.telemetry_units['rw_1'] = 'kg'
    with pytest.raises(PlannerError, match='LABEL_SOURCE_'):
        capture(result)


def test_unknown_instrument_exports_only_explicit_vector_and_does_not_alias_input():
    state = {'detector': {'dose': [1., 2.], 'row_id': 999, 'disabled': False}, 'diagnostics': [99.]*3}
    declared = empty_sources()
    state_field(declared['state'], state, ['detector', 'dose'], origin('laboratory.detector', 'dose', 'Gy', 'measured'))
    result = NS(final_state=state, provenance={'label_sources': declared}, metric_units={}, telemetry_units={})
    saved = capture(result)
    values = dict(selected_values({'physical_outcome': state, 'physical_label_sources': saved}))
    assert values == {'detector.dose[0]': 1., 'detector.dose[1]': 2.}
    saved['state']['detector.dose[0]']['producer'] = 'changed'
    assert declared['state']['detector.dose[0]']['producer'] == 'laboratory.detector'


def test_episode_keeps_component_origin_and_rejects_undeclared_or_changed_metric(ready_episode):
    from planner.plugins.training.graph_transformer.data.episode_contract import validate_episode
    value, _ = ready_episode.make(ready_episode.labels)
    descriptor = value['label_sources']['resource:memory_bytes']
    assert descriptor['unit'] == 'byte' and descriptor['origin']['producer'] == 'laboratory.storage'
    assert descriptor['fidelity'] == 'literal_fixture'
    value['metrics']['resource:memory_bytes'] += 1.
    with pytest.raises(PlannerError, match='LABEL_SOURCE_INVALID'):
        validate_episode(value)
    labels = deepcopy(ready_episode.labels); del labels['physical_label_sources']
    with pytest.raises(PlannerError, match='LABEL_SOURCE_MISSING'):
        ready_episode.make(labels)


@pytest.mark.parametrize('kind', ['telemetry', 'execution'])
def test_objective_keeps_producer_while_declared_units_are_converted(ready_episode, kind):
    from planner.domain.plans import schedule_hash
    data = ready_episode
    data.plan.scenario.config['objectives'] = [dict(name='cold', source=kind, metric='heat', unit='kJ',
                                                  reduction='max', direction='min')]
    labels = deepcopy(data.labels)
    labels['provenance']['plan_hash'] = schedule_hash(data.plan)
    labels['objectives'] = {'cold': 2.}
    labels['physical_label_sources'][kind]['heat'] = origin('laboratory.thermal', 'heat', 'J', 'calibrated_model')
    value, _ = data.make(labels)
    descriptor = value['label_sources']['objective:cold']
    assert descriptor['unit'] == 'kJ' and descriptor['origin']['unit'] == 'J'
    assert descriptor['origin']['producer'] == 'laboratory.thermal' and descriptor['fidelity'] == 'calibrated_model'
    del labels['physical_label_sources'][kind]['heat']
    with pytest.raises(PlannerError, match='LABEL_SOURCE_MISSING'):
        data.make(labels)


def test_sources_survive_manifest_model_and_cannot_merge_different_producers(ready_episode):
    from planner.plugins.training.graph_transformer.model.contracts import (
        build_model_contract,
        validate_model_contract,
    )
    from tests.planner.training.graph_transformer.model.test_model_contract import contract_inputs
    first, second = {}, {}
    episode, _ = ready_episode.make(ready_episode.labels)
    add_sources(first, episode)
    changed = deepcopy(episode)
    changed['label_sources']['resource:memory_bytes']['origin']['producer'] = 'another.storage'
    add_sources(second, changed)
    with pytest.raises(PlannerError, match='LABEL_SOURCE_CONFLICT'):
        merge_sources(first, second)
    merged = merge_sources(first, first)
    assert merged['resource:memory_bytes']['counts']['train'] == 2
    manifest, _, args = contract_inputs()
    head = 'resource:memory_bytes'
    manifest['head_label_sources'][head] = merged[head]
    manifest['target_normalization'][head] = deepcopy(manifest['target_normalization']['fixture_metric'])
    args.update(heads=[head], head_usage={head: 1},
        stages=[{'name': name, 'epochs': 1} for name in ('gds_imitation_pretrain', 'simulator_value_training')],
        selected={'stage': 'simulator_value_training', 'epoch': 2})
    model = build_model_contract(manifest, **args)
    assert model['head_label_sources'][head]['label_source'] == first[head]['source']
    del model['head_label_sources'][head]['label_source']['origin']
    with pytest.raises(PlannerError, match='LABEL_SOURCE_MISSING'):
        validate_model_contract(model)


def test_public_stage_rejects_missing_producer_without_negative_training_checkpoint(ready_evaluation, monkeypatch):
    from planner.plugins.training.graph_transformer.data import rollouts as evaluation
    original = evaluation.invoke
    def invoke(*args, **kwargs):
        result = original(*args, **kwargs)
        result.provenance.pop('label_sources', None)
        return result
    monkeypatch.setattr(evaluation, 'invoke', invoke)
    response = ready_evaluation.planner.simulate_training(ready_evaluation.selected, raise_on_error=False)
    assert not response['status'] and '0571_LABEL_SOURCE_MISSING' in response['error']
    assert not list((ready_evaluation.planner.run_directory/'simulation-checkpoints').glob('*.json'))


def test_public_dataset_manifest_and_model_keep_unknown_instrument_producer(ready_evaluation, monkeypatch):
    from planner.plugins.training.graph_transformer.data import episodes
    from planner.plugins.training.graph_transformer.data.manifests import validate_dataset_manifest
    from planner.plugins.training.graph_transformer.model.contracts import build_model_contract
    from planner.storage.local_project_store import digest
    from tests.planner.training.graph_transformer.model.test_model_contract import contract_inputs
    data = ready_evaluation
    monkeypatch.setattr(episodes, 'episode_record', build_episode)
    simulated = data.planner.simulate_training(data.selected)
    dataset = data.planner.build_dataset(simulated, max_pairs_per_instance=0)
    manifest = dataset.manifest
    head = 'resource:temperature_k'
    descriptor = manifest['head_label_sources'][head]['source']
    assert descriptor['origin']['producer'] == 'laboratory.thermometer' and descriptor['unit'] == 'K'
    assert manifest['head_label_sources'][head]['counts'] == {'train': 2}
    assert manifest['target_normalization'][head]['mean'] == [13.]
    _, _, args = contract_inputs()
    args.update(heads=[head], head_usage={head: 2},
        stages=[{'name': name, 'epochs': 1} for name in ('gds_imitation_pretrain', 'simulator_value_training')],
        selected={'stage': 'simulator_value_training', 'epoch': 2})
    model = build_model_contract(manifest, **args)
    assert model['head_label_sources'][head]['label_source'] == descriptor
    bad = deepcopy(manifest)
    del bad['head_label_sources'][head]['source']['origin']
    bad['dataset_id'] = digest({key: value for key, value in bad.items() if key != 'dataset_id'})
    with pytest.raises(PlannerError, match='LABEL_SOURCE_MISSING'):
        validate_dataset_manifest(bad)
    assert data.calls == [('twin', 42), ('twin', 43)]

from tests.planner.training.graph_transformer.data.test_dataset_manifest import manifest_factory  # noqa: F401 - pytest fixture dependency
from tests.planner.training.graph_transformer.data.test_training_instance_contract import input_factory  # noqa: F401 - pytest fixture dependency
