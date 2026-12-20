"""Analytical constant-rate FIFO clocks and the existing resource integration path."""

from copy import deepcopy

import pytest
from tests.planner.spacecraft.test_spacecraft_resource_contracts import schedule

from planner.domain import Action, DynamicConstraintFeedback, ExperimentIntent, TwinRunResult
from planner.errors import PlannerError
from planner.physics.data_transport.fluid_fifo import fifo_departure_segments
from planner.plugins.parameters import ParameterRegistry, registry_product
from planner.plugins.science.spacecraft.coverage.delivery import delivered_intervals
from planner.plugins.science.spacecraft.coverage.delivery import delivery_receipt
from planner.plugins.twin.spacecraft.spacecraft_resources import spacecraft_resource_trace
from planner.plugins.twin.spacecraft.spacecraft_storage import StorageLineage
from planner.plugins.parameter_passports import attach_passport


def clock(latency=2.):
    return {'status': 'VALID', 'receiver_id': 'earth', 'latency_s': latency, 'source_kind': 'synthetic'}


def test_empty_queue_cannot_transmit_future_production_at_capacity():
    result = fifo_departure_segments(generated_start_s=0., generated_end_s=6., chunk_rate_bytes_s=10.,
        consumed_before_bytes=0., initial_bytes=0., production_bytes_s=10., service_bytes_s=20., start_s=0., end_s=6.)
    assert result == [{'start_s': 0., 'end_s': 6., 'sent_start_s': 0., 'sent_end_s': 6.}]


def test_queue_drain_creates_exact_piecewise_clock_and_late_arrivals_are_clipped():
    lineage = StorageLineage([40.], delivery_clock=clock())
    lineage.append(0, 0., 10., [('observe', 'band', 10.)])
    lineage.consume(0, 140., timing={'start_s': 0., 'end_s': 10., 'initial_bytes': 40.,
                                    'production_bytes_s': 10., 'service_bytes_s': 20.})
    events = lineage.snapshot()['data_delivery_events']
    assert [(row['start_s'], row['end_s'], row['sent_start_s'], row['sent_end_s']) for row in events] == [(0., 4., 2., 4.), (4., 10., 4., 10.)]
    plan = schedule(); plan.snapshot.horizon_s = 10.
    action = Action(name='observe', goal_id='observe', target_id='fixture', kind='point', start_s=0., duration_s=10.,
                    parameters={'bands': ['band'], 'recording_streams': [{'band': 'band', 'group_fractions': [1.]}]})
    twin = TwinRunResult(name='fixture', schedule=plan, success=True, feedback=DynamicConstraintFeedback(name='none'),
                        final_state={'resources': lineage.snapshot()})
    assert delivered_intervals(twin, action, 'band', as_of_s=8.) == [[0., 6.]]
    assert delivered_intervals(twin, action, 'band') == [[0., 8.]]
    assert delivery_receipt(twin, action, 'band')['received_at_s'] == 12.
    assert delivered_intervals(twin, action, 'band', receiver_id='other-receiver') is None


def test_fifo_crossover_at_step_end_preserves_observed_and_initial_bytes():
    lineage = StorageLineage([2.], delivery_clock=clock())
    route = dict(station_id='s', receiver_id='earth', channel_id='a', transmission_action_id='send',
                 fragment_start=0., fragment_end=1., latency_s=2., routing_status='KNOWN')
    for step in range(4):
        lineage.append(0, float(step), step + 1., [('observe', 'band', 1.)])
        lineage.consume(0, 1.5, routes=[route], timing={
            'start_s': float(step), 'end_s': step + 1., 'initial_bytes': 2. - step * .5,
            'production_bytes_s': 1., 'service_bytes_s': 1.5,
        })
    state = lineage.snapshot()
    assert sum(row['bytes'] for row in state['data_receiver_initial_events']) == 2.
    for field in ('data_delivery_events', 'data_receiver_events'):
        rows = state[field]
        assert all(row['start_s'] < row['end_s'] for row in rows)
        assert sum(row['bytes'] for row in rows) == 4.
        assert rows[-1]['sent_end_s'] == 4. and rows[-1]['received_end_s'] == 6.


def test_fifo_keeps_a_positive_subnanosecond_segment():
    rows = fifo_departure_segments(generated_start_s=2.5, generated_end_s=4., chunk_rate_bytes_s=1.,
        consumed_before_bytes=0., initial_bytes=.5 - 1e-12, production_bytes_s=1.,
        service_bytes_s=1.5, start_s=3., end_s=4.)
    assert len(rows) == 2
    assert 0 < rows[-1]['end_s'] - rows[-1]['start_s'] < 1e-10
    assert rows[-1]['sent_end_s'] == 4.


def test_clock_segments_merge_across_many_resource_steps_without_losing_bytes():
    lineage = StorageLineage([0.], delivery_clock=clock(1.))
    for step in range(1000):
        lineage.append(0, float(step), float(step + 1), [('continuous', 'band', 10.)])
        lineage.consume(0, 10., timing={'start_s': float(step), 'end_s': float(step + 1), 'initial_bytes': 0.,
                                        'production_bytes_s': 10., 'service_bytes_s': 20.})
    events = lineage.snapshot()['data_delivery_events']
    assert len(events) == 1 and events[0]['bytes'] == 10000.
    assert events[0]['received_start_s'] == 1. and events[0]['received_end_s'] == 1001.


def test_missing_arrival_clock_is_not_zero_propagation():
    lineage = StorageLineage([0.])
    lineage.append(0, 0., 2., [('observe', 'band', 10.)])
    lineage.consume(0, 20., timing={'start_s': 0., 'end_s': 2., 'initial_bytes': 0.,
                                   'production_bytes_s': 10., 'service_bytes_s': 20.})
    state = lineage.snapshot()
    assert state['data_delivery_events'][0]['sent_end_s'] == 2.
    assert state['data_delivery_events'][0]['received_end_s'] is None
    assert state['data_delivery_clock']['status'] == 'UNKNOWN'


def plan_with_clock(step=2., latency=1.):
    plan = schedule()
    registry = ParameterRegistry.from_dict({'schema_version': 'parameter-registry-1.0', 'registry_id': 'transport',
        'configuration_id': 'clock-fixture', 'revision': 1, 'model_fidelity': 'parameter_only', 'validity_scope': 'structural',
        'parameters': [{'parameter_id': 'latency', 'label': 'Constant transport delay', 'quantity': 'time', 'unit': 's',
            'value': latency, 'parameter_bounds': [0., 100.], 'source_kind': 'synthetic', 'calibration_status': 'not_calibrated',
            'coverage': ['clock-fixture'], 'model_assumptions': ['Common receiver and constant delay'],
            'source_url_or_ref': 'analytic-fixture', 'retrieval_date': '2026-10-30', 'unknown_reason': None}]})
    intent = ExperimentIntent(name='input', snapshot=plan.snapshot, goals=plan.goals)
    plan.snapshot = attach_passport(intent, registry_product(registry)).snapshot
    resources = plan.snapshot.config['resources']
    resources['integration_step_s'] = step
    resources['storage']['delivery_clock'] = {'model': 'common_receiver_constant_delay', 'receiver_id': 'earth', 'latency_parameter': 'latency'}
    count = len(resources['storage']['capacity_bytes'])
    route = [1.] + [0.] * (count - 1)
    plan.actions = [Action(name='observe', goal_id='observe', target_id='fixture', kind='point', start_s=0., duration_s=2.,
        parameters={'bands': ['GP2'], 'additional_power_w': 0., 'recording_streams': [
            {'band': 'GP2', 'group_fractions': route, 'sample_rate_hz': 40., 'streams': 1, 'bits_per_sample': 2, 'representation': 'real'}]}),
        Action(name='send', goal_id='send', target_id='earth', kind='downlink', start_s=2., duration_s=4.,
               parameters={'data_mode': 'independent', 'channel_rates_bps': [160.], 'group_fractions': route, 'additional_power_w': 0.})]
    return plan


def test_resource_clock_is_grid_invariant_and_uses_the_bound_parameter_registry():
    results = []
    for step in (2., .5):
        plan = plan_with_clock(step); original = deepcopy(plan.to_dict())
        _, _, state = spacecraft_resource_trace(plan)
        assert plan.to_dict() == original
        twin = TwinRunResult(name='fixture', schedule=plan, success=True, feedback=DynamicConstraintFeedback(name='none'), final_state={'resources': state})
        receipt = delivery_receipt(twin, plan.actions[0], 'GP2', receiver_id='earth')
        assert receipt['status'] == 'DELIVERED' and receipt['received_at_s'] == 4.
        assert delivered_intervals(twin, plan.actions[0], 'GP2', as_of_s=3.5) == [[0., 1.]]
        assert state['data_delivery_clock']['registry_hash'] == plan.snapshot.config['parameter_registry_binding']['registry_hash']
        results.append(state['data_delivery_events'])
    assert results[0] == results[1]


def test_invalid_generation_or_service_cannot_get_an_arrival_timestamp():
    with pytest.raises(PlannerError, match='FIFO_TIMING_INVALID'):
        fifo_departure_segments(generated_start_s=0., generated_end_s=2., chunk_rate_bytes_s=10.,
            consumed_before_bytes=0., initial_bytes=0., production_bytes_s=0., service_bytes_s=20., start_s=0., end_s=2.)
