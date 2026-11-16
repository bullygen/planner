"""Explicit non-radio payload groups and passport-bound encoded bit rates."""

from copy import deepcopy

import pytest
from spacecraft.test_delivery_clock import plan_with_clock

from mission_planner.domain import ExperimentIntent, ObservationGoal
from mission_planner.errors import PlannerError
from mission_planner.plugins.parameters import ParameterRegistry, registry_product
from mission_planner.plugins.twin.spacecraft.spacecraft_resources import recording_rates
from mission_planner.plugins.twin.spacecraft.spacecraft_resources import spacecraft_resource_trace
from mission_planner.plugins.parameter_passports import attach_passport
from mission_planner.plugins.scheduler.spacecraft.spacecraft_downlink import apply_recording_bus


def payload_plan():
    plan = plan_with_clock()
    data = deepcopy(plan.scenario.config['parameter_registry'])
    data['parameters'].append({**data['parameters'][0], 'parameter_id': 'payload.rate', 'label': 'Encoded payload rate',
        'quantity': 'data_rate', 'unit': 'bit/s', 'value': 80., 'parameter_bounds': None})
    registry = ParameterRegistry.from_dict(data)
    plan.scenario = attach_passport(ExperimentIntent(name='payload-input', scenario=plan.scenario, goals=plan.goals),
                                   registry_product(registry)).scenario
    resources = plan.scenario.config['resources']
    resources.update(cryogenic_receiver_groups=[], cryocooler_available=False,
        formatter={'receiver_groups': ['EUV'], 'idle_power_w': 0., 'authoritative_mode_power_w': {'EUV': 12.}})
    action = plan.actions[0]
    route = action.parameters['recording_streams'][0]['group_fractions']
    action.parameters.update(bands=['EUV'], produces_observations=True, recording_streams=[
        {'band': 'EUV', 'representation': 'encoded', 'rate_parameter': 'payload.rate', 'group_fractions': route}])
    return plan, registry


def test_payload_uses_explicit_power_rate_and_has_no_implicit_cryo_requirement():
    plan, registry = payload_plan()
    errors, trace, final = spacecraft_resource_trace(plan)
    assert not errors
    assert trace[0]['load_w'] == 292.
    assert sum(row['bytes'] for row in final['data_delivery_events']) == 20.
    assert final['data_delivery_events'][0]['received_end_s'] == 4.
    goal = ObservationGoal(name='encoded', target_id='source', kind='point', duration_s=2., parameters=deepcopy(plan.actions[0].parameters))
    apply_recording_bus(goal, 'bus', parameter_registry=registry)
    assert goal.parameters['resource_demands']['bus'] == 80.
    assert goal.resources == ['bus']


@pytest.mark.parametrize('change,code', [('missing', 'RECORDING_RATE_UNKNOWN'), ('unknown', 'PARAMETER_SOURCE_UNKNOWN'),
    ('negative', 'SAMPLING_INVALID'), ('wrong_unit', 'UNIT_INCOMPATIBLE')])
def test_encoded_rate_requires_a_positive_explicit_rate_passport(change, code):
    plan, registry = payload_plan()
    data = registry.to_dict()
    rate = data['parameters'][-1]
    if change == 'unknown':
        rate['source_kind'] = 'unknown'
    elif change == 'negative':
        rate['value'] = -1.
    elif change == 'wrong_unit':
        rate.update(quantity='time', unit='s')
    with pytest.raises(PlannerError, match=code):
        recording_rates(plan.actions[0].parameters['recording_streams'], 7,
                        parameter_registry=None if change == 'missing' else data)


def test_custom_payload_declares_its_cold_chain_even_when_empty():
    plan, _ = payload_plan()
    del plan.scenario.config['resources']['cryogenic_receiver_groups']
    with pytest.raises(PlannerError, match='PHYSICAL_INPUT_MISSING'):
        spacecraft_resource_trace(plan)


@pytest.mark.parametrize('kind,extra,expected_bytes', [
    ('cryocooler_failure', {}, 20.), ('one_receiver_group_failure', {'band': 'EUV'}, 10.)])
def test_faults_only_disable_the_declared_payload_dependencies(kind, extra, expected_bytes):
    plan, _ = payload_plan()
    plan.scenario.config['hardware_failures'] = [{'type': kind, 'at_s': 1.,
        'load_w': [{'start_s': 0., 'end_s': 6., 'value': 280.}], **extra}]
    _, _, state = spacecraft_resource_trace(plan)
    assert sum(row['bytes'] for row in state['data_delivery_events']) == expected_bytes
    losses = [row for row in state['data_loss_intervals'] if row['reason'] == 'receiver_powered_off']
    assert bool(losses) == (kind == 'one_receiver_group_failure')
    if losses:
        assert losses[0]['start_s'] == 1. and losses[0]['end_s'] == 2.
