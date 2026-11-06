"""Independent analytical age areas and explicit missing-state behavior."""

import pytest

from mission_planner.errors import PlannerError
from mission_planner.physics.data_transport.freshness import age_of_information
from mission_planner.physics.data_transport.freshness import regular_sampling_capture_probability


def test_age_resets_at_delivery_not_generation_and_matches_triangle_areas():
    rows = []
    result = age_of_information([(2., 4.), (6., 8.)], start_s=0., end_s=10., initial_generated_at_s=0., segment_sink=rows.append)
    # [0,4]: 8; [4,8]: 16; [8,10]: 6 seconds squared.
    assert result['known_integral_s2'] == 30.
    assert result['mean_age_s'] == 3. and result['maximum_age_s'] == 6. and result['final_age_s'] == 4.
    assert [row['area_s2'] for row in rows] == [8., 16., 6.]


def test_unknown_initial_age_has_no_invented_zero_average():
    result = age_of_information([(2., 4.)], start_s=0., end_s=10.)
    assert result['status'] == 'UNKNOWN' and result['mean_age_s'] is result['maximum_age_s'] is None
    assert result['unknown_duration_s'] == 4. and result['known_duration_s'] == 6.
    assert result['mean_age_on_known_interval_s'] == 5. and result['final_age_s'] == 8.
    empty = age_of_information([], start_s=0., end_s=10.)
    assert empty['final_age_s'] is empty['mean_age_on_known_interval_s'] is None


def test_old_receipts_cannot_resolve_a_potentially_newer_unknown_initial_version():
    result = age_of_information([(-4., 1.), (-6., 2.), (-2., 3.)], start_s=0., end_s=10.)
    assert result['final_age_s'] is result['mean_age_s'] is None
    assert result['known_duration_s'] == 0. and result['unknown_duration_s'] == 10.
    assert result['unresolved_initial_updates'] == 2
    assert result['obsolete_or_duplicate_updates'] == 1
    resolved = age_of_information([(-4., 1.), (0., 5.)], start_s=0., end_s=10.)
    assert resolved['final_age_s'] == 10. and resolved['known_duration_s'] == 5.
    assert resolved['mean_age_s'] is None


def test_unknown_initial_state_is_not_filled_by_a_partial_pre_window_receipt():
    from mission_planner.plugins.science.data_transport.delivery_metrics import delivery_summary
    context, receipts = delivery_fixture()
    context['streams'] = [context['streams'][0] | {'initial_generated_at_s': None}]
    context['products'] = [context['products'][0] | {'generated_at_s': -5.}]
    receipts = [receipts[0] | {'received_at_s': -2.}]
    result = delivery_summary(context, receipts)
    assert result['streams']['main']['final_age_s'] is None
    assert result['metrics']['available_unique_bytes_by_end'] == 20.


def test_stale_and_retransmitted_versions_do_not_make_information_older():
    expected = age_of_information([(3., 4.)], start_s=0., end_s=10., initial_generated_at_s=0.)
    actual = age_of_information([(3., 4.), (1., 5.), (3., 7.)], start_s=0., end_s=10., initial_generated_at_s=0.)
    for key in ('mean_age_s', 'maximum_age_s', 'final_age_s'):
        assert actual[key] == expected[key]
    assert actual['obsolete_or_duplicate_updates'] == 2


def test_boundary_arrivals_and_final_only_observation():
    start = age_of_information([(0., 0.)], start_s=0., end_s=10.)
    assert start['status'] == 'VALID' and start['mean_age_s'] == 5.
    end = age_of_information([(10., 10.)], start_s=0., end_s=10.)
    assert end['mean_age_s'] is None and end['final_age_s'] == 0.
    both = age_of_information([(0., 0.), (10., 10.)], start_s=0., end_s=10.)
    assert both['mean_age_s'] == 5. and both['maximum_age_s'] == 10. and both['final_age_s'] == 0.


@pytest.mark.parametrize('updates', [[(5., 4.)], [(1., 5.), (2., 4.)], [(1., -1.)], [(float('nan'), 1.)]])
def test_noncausal_or_invalid_timestamps_are_rejected(updates):
    with pytest.raises(PlannerError, match='FRESHNESS_INPUT_INVALID'):
        age_of_information(updates, start_s=0., end_s=10.)


def test_long_horizon_is_analytic_and_stream_processing_can_be_cancelled():
    result = age_of_information([], start_s=0., end_s=1e9, initial_generated_at_s=0.)
    assert result['mean_age_s'] == 5e8
    calls = []
    def check():
        calls.append(True)
        if len(calls) == 3:
            raise PlannerError('CANCELLED', 'Three scalar events only')
    with pytest.raises(PlannerError, match='CANCELLED'):
        age_of_information(((float(i), float(i)) for i in range(1000000000)),
                           start_s=0., end_s=1e9, control_check=check)
    assert len(calls) == 3


def test_periodic_capture_law_is_only_an_explicit_idealized_benchmark():
    assert regular_sampling_capture_probability(event_duration_s=2., cadence_s=10.) == .2
    assert regular_sampling_capture_probability(event_duration_s=20., cadence_s=10.) == 1.
    assert regular_sampling_capture_probability(event_duration_s=0., cadence_s=10.) == 0.
    # Independent phase enumeration of instantaneous sample hits, not a formula copy.
    for length in (0., 2., 3.7, 10., 15.):
        phases = ((index + .5) * 10. / 1000 for index in range(1000))
        captured = sum(any(phase <= sample < phase + length for sample in (0., 10., 20.)) for phase in phases)
        assert captured / 1000 == pytest.approx(regular_sampling_capture_probability(event_duration_s=length, cadence_s=10.))


def delivery_fixture():
    context = {'schema_version': 'delivery-observations-1.0', 'receiver_id': 'science-centre',
        'start_s': 0., 'end_s': 10., 'units': {'time': 's', 'volume': 'byte'}, 'receipt_history_complete': True,
        'streams': [{'stream_id': name, 'initial_generated_at_s': initial, 'source_ref': 'literal-initial-state'}
                    for name, initial in [('main', 0.), ('autonomous', None)]],
        'products': [
            {'product_id': 'a', 'stream_id': 'main', 'generated_at_s': 2., 'size_bytes': 20., 'deadline_s': 5., 'source_ref': 'literal-a'},
            {'product_id': 'b', 'stream_id': 'autonomous', 'generated_at_s': 6., 'size_bytes': 30., 'deadline_s': 12., 'source_ref': 'literal-b'}]}
    receipts = [{'product_id': name, 'received_at_s': time, 'usable': True, 'source_ref': 'literal-receipt'}
                for name, time in [('a', 4.), ('a', 7.), ('b', 8.)]]
    return context, receipts


def test_unique_delivery_deadlines_and_independent_streams():
    from mission_planner.plugins.science.data_transport.delivery_metrics import delivery_summary
    context, receipts = delivery_fixture()
    result = delivery_summary(context, receipts)
    metrics = result['metrics']
    assert metrics['unique_delivered_bytes'] == 50. and metrics['duplicate_usable_receipts'] == 1
    assert metrics['deadline_success_fraction'] == 1. and metrics['due_deadlines'] == metrics['pending_deadlines'] == 1
    assert metrics['mean_delivery_latency_s'] == 2.
    assert result['streams']['main']['mean_age_s'] == pytest.approx(3.8)
    assert result['streams']['autonomous']['mean_age_s'] is None
    assert metrics['worst_stream_mean_age_s'] is None and metrics['worst_stream_final_age_s'] == 8.
    assert result['loss_status'].startswith('not_evaluated')


@pytest.mark.parametrize('incomplete', ['history', 'quality'])
def test_incomplete_receipts_keep_observed_values_separate(incomplete):
    from mission_planner.plugins.science.data_transport.delivery_metrics import delivery_summary
    context, receipts = delivery_fixture()
    if incomplete == 'history': context['receipt_history_complete'] = False
    else: receipts[2]['usable'] = None
    result = delivery_summary(context, receipts)
    assert result['status'] == 'UNKNOWN'
    assert result['metrics']['unique_delivered_bytes'] is result['metrics']['deadline_success_fraction'] is None
    assert result['metrics']['known_usable_delivered_bytes'] == (50. if incomplete == 'history' else 20.)
    assert result['metrics']['worst_stream_final_age_s'] is None


def test_stale_delivery_and_unusable_data_never_reset_another_stream():
    from mission_planner.plugins.science.data_transport.delivery_metrics import delivery_summary
    context, receipts = delivery_fixture()
    receipts[2]['usable'] = False
    result = delivery_summary(context, receipts)
    assert result['metrics']['unique_delivered_bytes'] == 20.
    assert result['streams']['autonomous']['final_age_s'] is None
    context['products'][1]['deadline_s'] = 9.
    result = delivery_summary(context, receipts)
    assert result['metrics']['deadline_success_fraction'] == .5


def test_product_identity_and_causality_are_not_inferred_from_traffic_volume():
    from mission_planner.plugins.science.data_transport.delivery_metrics import delivery_summary
    context, receipts = delivery_fixture()
    context['products'].append(context['products'][0].copy())
    with pytest.raises(PlannerError, match='DELIVERY_PRODUCT_CONFLICT'):
        delivery_summary(context, receipts)
    context, receipts = delivery_fixture(); receipts[0]['received_at_s'] = 1.
    with pytest.raises(PlannerError, match='DELIVERY_DATA_INVALID'):
        delivery_summary(context, receipts)


def test_common_msb_infer_accepts_delivery_data_and_rejects_mutation():
    from mission_planner.app.manipulator import MissionPlanner
    from mission_planner.domain import EngineProfile, MissionProject, ScenarioSnapshot
    from mission_planner.plugins.science.data_transport.delivery_metrics import DataFreshnessScienceEngine
    from mission_planner.plugins.science.data_transport.delivery_metrics import delivery_dataset
    scene = ScenarioSnapshot(name='delivery', scenario='spacecraft', epoch_utc='2026-01-01T00:00:00Z',
        horizon_s=10., time_quantum_s=1., profile=EngineProfile(name='delivery', science='data_freshness'), sandbox=True)
    context, receipts = delivery_fixture()
    data = delivery_dataset(scene, context=context, receipts=receipts, schedule_hash='literal-schedule',
                            source_ref='analytical-fixture', source_kind='synthetic')
    before = data.to_dict()
    planner = MissionPlanner(MissionProject(name='freshness'))
    planner.project.add_item(data)
    result = planner.infer(data)
    assert result.metrics['unique_delivered_bytes'] == 50. and result.metric_units['unique_delivered_bytes'] == 'byte'
    assert data.to_dict() == before and not result.provenance['hardware_certified']
    data.records[0]['received_at_s'] = 3.
    with pytest.raises(PlannerError, match='DELIVERY_DATA_CHANGED'):
        DataFreshnessScienceEngine().infer(data)
