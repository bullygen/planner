"""Analytical scalar measurements; no real solar catalogue or spacecraft run."""

from copy import deepcopy

import pytest

from planner import MissionPlanner
from planner.domain import EngineProfile, MissionProject, ScenarioSnapshot
from planner.errors import PlannerError
from planner.plugins.parameters import ParameterRegistry
from planner.plugins.science.spacecraft.solar_events import SolarEventScienceEngine
from planner.plugins.science.spacecraft.solar_events import solar_dataset
from planner.plugins.science.spacecraft.solar_events import solar_summary


def context():
    parameters = [('threshold', 'irradiance', 'W/m2', 5.), ('minimum_exposure', 'time', 's', 1.),
                  ('merge_gap', 'time', 's', 0.), ('minimum_match_overlap', 'time', 's', 0.),
                  ('processing_delay', 'time', 's', 1.)]
    registry = ParameterRegistry.from_dict({'schema_version': 'parameter-registry-1.0', 'registry_id': 'solar-fixture',
        'configuration_id': 'synthetic-detector', 'revision': 1, 'model_fidelity': 'parameter_only', 'validity_scope': 'structural',
        'parameters': [{'parameter_id': key, 'label': key, 'quantity': quantity, 'unit': unit, 'value': value,
            'parameter_bounds': None, 'source_kind': 'synthetic', 'calibration_status': 'not_calibrated',
            'coverage': ['synthetic-detector'], 'model_assumptions': ['Scalar analytic fixture, no flight values'],
            'source_url_or_ref': 'fixture', 'retrieval_date': '2026-10-30', 'unknown_reason': None}
            for key, quantity, unit, value in parameters]})
    return {'schema_version': 'solar-event-observations-1.0', 'instrument_id': 'main-imager', 'event_class': 'flare',
        'start_s': 0., 'end_s': 30., 'measurement_unit': 'W/m2', 'parameter_registry': registry.to_dict(),
        'response': {'status': 'model_known', **{key + '_parameter': key for key, *_ in parameters}},
        'observation_history_complete': True, 'event_catalog_complete': True,
        'events': [event('e1', 2., 5.), event('e2', 10., 13.)]}


def event(name, start, end):
    return {'event_id': name, 'event_class': 'flare', 'start_s': start, 'end_s': end, 'source_ref': 'synthetic-truth'}


def measurement(name, start, end, signal, received=None, delivery='DELIVERED'):
    return {'measurement_id': name, 'intervals_s': [[start, end]], 'executed': True, 'usable': True,
            'signal': signal, 'delivery_status': delivery, 'received_at_s': received, 'source_ref': 'literal-measurement'}


def observations():
    return [measurement('positive', 2., 4., 6., 6.), measurement('covered-not-detected', 10., 12., 3., 14.),
            measurement('false-alarm', 20., 21., 7., 22.)]


def set_parameter(config, identifier, value):
    raw = config['parameter_registry']
    row = next(row for row in raw['parameters'] if row['parameter_id'] == identifier)
    row['value'] = value
    if value is None:
        row.update(source_kind='unknown', source_url_or_ref=None, unknown_reason='Unspecified response')


def test_coverage_is_not_detection_and_noise_alerts_remain_false_positives():
    report = solar_summary(context(), observations())
    metric = report['metrics']
    assert metric['structural_coverage_fraction'] == 1.
    assert metric['science_detectable_fraction'] == metric['detection_precision'] == .5
    assert metric['false_positive_detections'] == 1
    assert metric['delivered_event_fraction'] == .5
    assert metric['mean_first_delivered_detection_delay_s'] == 5.  # arrival 6 + processing 1 - event start 2
    assert report['status'] == 'VALID'


def test_truth_labels_do_not_influence_detector_outputs():
    config = context(); data = observations()
    first = solar_summary(config, data)
    config['events'][0].update(start_s=25., end_s=27.)
    second = solar_summary(config, data)
    assert first['detections'] == second['detections']
    assert first['receiver_detections'] == second['receiver_detections']
    assert second['metrics']['science_detectable_fraction'] == 0.


@pytest.mark.parametrize('field', ['threshold', 'minimum_exposure', 'merge_gap', 'minimum_match_overlap'])
def test_missing_response_is_unknown_even_when_geometry_covers_events(field):
    config = context(); set_parameter(config, field, None)
    report = solar_summary(config, observations())
    assert report['metrics']['structural_coverage_fraction'] == 1.
    assert report['metrics']['science_detectable_fraction'] is report['metrics']['detection_precision'] is None
    assert report['status'] == 'UNKNOWN'
    assert solar_summary(config, [])['metrics']['science_detectable_fraction'] is None


def test_processing_delay_is_never_zero_by_default_or_ignored_at_deadline():
    config = context(); set_parameter(config, 'processing_delay', None)
    report = solar_summary(config, observations())
    assert report['metrics']['science_detectable_fraction'] == .5
    assert report['metrics']['delivered_event_fraction'] is None
    assert report['metrics']['mean_first_delivered_detection_delay_s'] is None
    config = context(); set_parameter(config, 'processing_delay', 40.)
    report = solar_summary(config, observations())
    assert report['metrics']['delivered_event_fraction'] == 0.
    assert report['metrics']['mean_first_delivered_detection_delay_s'] is None


def test_receiver_does_not_use_an_undelivered_positive_bridge():
    config = context(); config['events'] = [event('a', 1., 2.), event('b', 4., 5.)]
    data = [measurement('a', 1., 2., 6., 3.), measurement('bridge', 2., 4., 6., delivery='NOT_DELIVERED'),
            measurement('b', 4., 5., 6., 6.)]
    report = solar_summary(config, data)
    assert len(report['detections']) == 1 and len(report['receiver_detections']) == 2
    assert report['metrics']['delivered_event_fraction'] == 1.
    assert report['metrics']['science_detectable_fraction'] == .5  # Full-data clustering cannot separate two events.


def test_pre_event_alert_does_not_create_negative_detection_delay():
    config = context(); config['events'] = [event('flare', 10., 15.)]
    data = [measurement('early-false-alert', 8., 10., 6., 10.), measurement('event-sample', 10., 12., 6., 16.)]
    report = solar_summary(config, data)
    assert len(report['receiver_detections']) == 1
    assert report['event_delivery_times'][0]['first_available_s'] == 17.
    assert report['metrics']['mean_first_delivered_detection_delay_s'] == 7.


def test_latency_waits_for_enough_compatible_received_exposure():
    config = context(); config['events'] = [event('flare', 10., 16.)]
    set_parameter(config, 'minimum_match_overlap', 3.)
    data = [measurement('one', 10., 12., 6., 14.), measurement('two', 12., 14., 6., 20.)]
    report = solar_summary(config, data)
    assert report['metrics']['mean_first_delivered_detection_delay_s'] == 11.


def test_sparse_matching_is_maximum_cardinality_and_ambiguous_timing_is_unknown():
    config = context(); config['events'] = [event('broad', 1., 10.), event('short', 1., 2.)]
    data = [measurement('shared', 1., 2., 6., 3.), measurement('broad-only', 8., 9., 6., 10.)]
    report = solar_summary(config, data)
    assert report['metrics']['science_detectable_fraction'] == 1.
    assert report['metrics']['mean_first_delivered_detection_delay_s'] is None
    assert report['delivery_timing_status'] == 'UNKNOWN'
    broad = solar_summary(config, [measurement('single-alert', 1., 9., 6., 10.)])
    assert broad['metrics']['science_detectable_fraction'] == .5


@pytest.mark.parametrize('missing', ['history', 'catalogue', 'censored', 'quality'])
def test_incomplete_evidence_does_not_become_a_success_fraction(missing):
    config, data = context(), observations()
    if missing == 'history': config['observation_history_complete'] = False
    elif missing == 'catalogue': config['event_catalog_complete'] = False
    elif missing == 'censored': config['events'][0]['start_s'] = -1.
    else: data[0]['usable'] = None
    report = solar_summary(config, data)
    assert report['metrics']['science_detectable_fraction'] is None
    assert report['metrics']['detection_precision'] is None
    assert report['status'] == 'UNKNOWN'


def test_matching_memory_guard_precedes_sparse_allocation(monkeypatch):
    config = context(); config['memory_budget_bytes'] = 1
    monkeypatch.setattr('planner.plugins.science.spacecraft.solar_events.csr_matrix',
                        lambda *args, **kwargs: pytest.fail('No allocation before memory admission'))
    with pytest.raises(PlannerError, match='SCIENCE_MEMORY_BUDGET'):
        solar_summary(config, observations())


def test_registered_msb_inference_and_immutable_inputs():
    config, data = context(), observations()
    scene = ScenarioSnapshot(name='solar', scenario='spacecraft', epoch_utc='2026-01-01T00:00:00Z',
        horizon_s=30., time_quantum_s=1., profile=EngineProfile(name='solar', science='solar_events'), sandbox=True)
    dataset = solar_dataset(scene, context=config, measurements=data, schedule_hash='literal-schedule',
                            source_ref='analytic-fixture', source_kind='synthetic')
    original = deepcopy(dataset.to_dict())
    planner = MissionPlanner(MissionProject(name='solar'))
    planner.project.add_item(dataset)
    result = planner.infer(dataset)
    assert result.metrics['science_detectable_fraction'] == .5 and dataset.to_dict() == original
    assert result.metric_units['mean_first_delivered_detection_delay_s'] == 's'
    assert not result.provenance['hardware_certified']
    dataset.records[0]['signal'] = 100.
    with pytest.raises(PlannerError, match='SOLAR_DATA_CHANGED'):
        SolarEventScienceEngine().infer(dataset)


def test_planned_measurement_cannot_supply_a_scientific_signal():
    data = observations(); data[0]['executed'] = False
    with pytest.raises(PlannerError, match='SOLAR_DATA_INVALID'):
        solar_summary(context(), data)


def test_receiver_age_and_monitoring_gaps_use_distinct_clocks():
    config=context()
    config.update(start_s=0.,end_s=10.,events=[],freshness={'receiver_id':'earth','initial_generated_at_s':None})
    rows=[{'measurement_id':'a','intervals_s':[[1.,3.]],'executed':True,'usable':True,'signal':7.,
           'delivery_status':'DELIVERED','received_at_s':6.,'source_ref':'controlled'}]
    summary=solar_summary(config,rows)
    assert summary['metrics']['receiver_final_age_s']==7.
    assert summary['metrics']['receiver_mean_age_s'] is None
    assert summary['receiver_age']['known_receipts']['unknown_duration_s']==6.
    assert summary['metrics']['usable_monitoring_fraction']==.2 and summary['metrics']['maximum_monitoring_gap_s']==7.
    config['freshness']['initial_generated_at_s']=0.
    assert solar_summary(config,rows)['metrics']['receiver_mean_age_s']==pytest.approx((18.+20.)/10.)
    rows[0].update(delivery_status='UNKNOWN',received_at_s=None)
    assert solar_summary(config,rows)['metrics']['receiver_final_age_s'] is None
