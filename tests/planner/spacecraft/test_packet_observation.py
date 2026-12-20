"""Six-second resource execution -> complete packets -> receiver science, no SOAP."""

from copy import deepcopy

import pytest
from tests.planner.spacecraft.test_delivery_clock import plan_with_clock

from planner import MissionPlanner
from planner.domain import DynamicConstraintFeedback, MissionProject, ObservationGoal, TwinRunResult
from planner.errors import PlannerError
from planner.plugins.science.data_transport.delivery_metrics import DataFreshnessScienceEngine
from planner.plugins.science.spacecraft.packet_observation import PacketDeliveryObservationEngine
from planner.plugins.twin.spacecraft.spacecraft_resources import spacecraft_resource_trace


def packet_plan(latency=1.):
    plan = plan_with_clock(latency=latency)
    plan.snapshot.profile.observation = 'packet_delivery'
    plan.snapshot.profile.science = 'data_freshness'
    plan.snapshot.config['science'] = {'delivery': {
        'asset_id': 'literal-laboratory-asset', 'receiver_id': 'earth',
        'generation_timestamp': 'acquisition_end', 'product_granularity': 'action_band',
        'streams': [{'stream_id': 'flux', 'initial_generated_at_s': 0., 'source_ref': 'analytic-initial-state'}]}}
    action = plan.actions[0]
    action.parameters.update(produces_observations=True, information_streams={'GP2': 'flux'}, delivery_deadline_s=5.)
    plan.goals.add(ObservationGoal(name=action.goal_id, target_id=action.target_id, kind=action.kind,
        duration_s=action.duration_s, parameters=deepcopy(action.parameters)))
    return plan


def resource_execution(plan):
    errors, trace, final = spacecraft_resource_trace(plan)
    assert not errors
    return TwinRunResult(name='literal-resource-execution', schedule=plan, success=True,
        executed_actions=[action.clone() for action in plan.actions], telemetry=trace,
        feedback=DynamicConstraintFeedback(name='none'), final_state={'resources': final})


def infer(plan):
    data = PacketDeliveryObservationEngine().generate(resource_execution(plan))
    return data, DataFreshnessScienceEngine().infer(data)


def test_registered_resource_to_science_path_preserves_input_and_exact_age(monkeypatch):
    from unittest.mock import Mock
    from planner.plugins.science.spacecraft.coverage import delivery
    select = Mock(wraps=delivery._records)
    monkeypatch.setattr(delivery, '_records', select)
    twin = resource_execution(packet_plan())
    original = twin.to_dict()
    planner = MissionPlanner(MissionProject(name='literal-packets'))
    planner.project.add_item(twin)
    data = planner.synthesize(twin, seed=17)
    result = planner.infer(data)
    assert select.call_count == 1
    assert data.arrays['products'][0]['size_bytes'] == 20.
    assert data.arrays['products'][0]['generated_at_s'] == 2.
    assert data.records[0]['received_at_s'] == 4. and data.records[0]['usable']
    assert result.metrics['unique_delivered_bytes'] == 20.
    assert result.metrics['mean_delivery_latency_s'] == 2.
    # Age t on [0,4), then t-2 on [4,6]: area 8+6 = 14 s^2.
    assert result.metrics['worst_stream_mean_age_s'] == pytest.approx(14 / 6)
    assert result.metrics['deadline_success_fraction'] == 1.
    assert result.inference['status'] == 'VALID'
    assert not result.provenance['hardware_certified']
    assert twin.to_dict() == original


def test_delivery_after_horizon_does_not_refresh_the_receiver():
    data, result = infer(packet_plan(latency=4.))
    assert data.records[0]['received_at_s'] == 7.
    assert result.metrics['unique_delivered_bytes'] == 0.
    assert result.metrics['deadline_success_fraction'] == 0.
    assert result.metrics['worst_stream_mean_age_s'] == 3.
    assert result.metrics['mean_delivery_latency_s'] is None


@pytest.mark.parametrize('mutation', ['missing_clock', 'different_receiver'])
def test_unknown_receiver_history_never_becomes_zero_delivery(mutation):
    plan = packet_plan()
    if mutation == 'missing_clock':
        del plan.snapshot.config['resources']['storage']['delivery_clock']
    else:
        plan.snapshot.config['science']['delivery']['receiver_id'] = 'another-receiver'
    data, result = infer(plan)
    assert not data.arrays['receipt_history_complete'] and not data.records
    assert result.inference['status'] == 'UNKNOWN'
    assert result.metrics['unique_delivered_bytes'] is None
    assert result.metrics['worst_stream_mean_age_s'] is None


def test_empty_observation_set_does_not_prove_another_receivers_history():
    plan = packet_plan()
    plan.actions.clear()
    plan.snapshot.config['science']['delivery']['receiver_id'] = 'another-receiver'
    data, result = infer(plan)
    assert not data.arrays['products'] and not data.arrays['receipt_history_complete']
    assert result.metrics['unique_delivered_bytes'] is None


def test_product_identity_is_independent_of_transmission_schedule():
    earlier, _ = infer(packet_plan())
    plan = packet_plan()
    plan.actions[1].start_s = 3.
    plan.actions[1].duration_s = 3.
    later, _ = infer(plan)
    assert earlier.arrays['products'][0]['product_id'] == later.arrays['products'][0]['product_id']
    assert earlier.records[0]['received_at_s'] == 4.
    assert later.records[0]['received_at_s'] == 5.


def test_corrupted_frame_transmits_bytes_but_cannot_refresh_science():
    plan = packet_plan()
    plan.snapshot.config['observation_failures'] = [{'type': 'scan_failed', 'scan_ids': ['observe']}]
    data, result = infer(plan)
    assert data.records[0]['received_at_s'] == 4. and data.records[0]['usable'] is False
    assert result.metrics['unique_delivered_bytes'] == 0.
    assert result.metrics['worst_stream_mean_age_s'] == 3.


@pytest.mark.parametrize('streams', [[{'stream_id': []}], [{'stream_id': 'x'}]])
def test_invalid_stream_catalogue_is_a_structured_error(streams):
    plan = packet_plan()
    plan.snapshot.config['science']['delivery']['streams'] = streams
    with pytest.raises(PlannerError, match='DELIVERY_DATA_INVALID'):
        PacketDeliveryObservationEngine().generate(resource_execution(plan))
