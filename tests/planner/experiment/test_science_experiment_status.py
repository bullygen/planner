"""A finite diagnostic from an unknown estimator must not certify an experiment."""

from types import SimpleNamespace

import pytest
from tests.planner.experiment.test_experiment_protocol import definition
from tests.planner.experiment.test_experiment_protocol import observation
from tests.planner.spacecraft.test_packet_observation import infer
from tests.planner.spacecraft.test_packet_observation import packet_plan
from tests.planner.spacecraft.test_solar_observation import generate
from tests.planner.spacecraft.test_solar_observation import solar_plan

from planner.domain import ScienceEvaluation
from planner.plugins.experiment.experiment_results import compare_runs
from planner.plugins.experiment.experiments import ExperimentProtocol
from planner.plugins.experiment.intent_experiment import science_check
from planner.plugins.science.astrometry.antennaarray import FisherScienceEngine
from planner.plugins.science.spacecraft.solar_events import SolarEventScienceEngine


def test_known_solar_count_does_not_hide_an_unknown_detector_in_comparison():
    plan = solar_plan()
    plan.scenario.config['science']['solar']['context']['response']['status'] = 'unknown'
    result = SolarEventScienceEngine().infer(generate(plan))
    assert result.metrics['known_detections'] == 0 and result.inference['status'] == 'UNKNOWN'
    check = science_check(result, 'synthetic-solar-result')
    value = definition()
    value['metrics'][0].update(metric_id='detections', unit='1', direction='max', requires_identifiable=False)
    value['aggregation']['plots'] = ['detections']
    value['fidelity_policy']['required_checks'] = ['science', 'compute_budget']
    protocol = ExperimentProtocol.from_dict(value)
    records = [observation(protocol, method_id=method,
        checks={'science': check}, metrics={'detections': {'value': result.metrics['known_detections'],
            'unit': '1', 'source_ref': 'synthetic-solar-result'}}) for method in ('reference', 'candidate')]
    assert all(row['status'] == 'UNKNOWN' for row in records)
    report = compare_runs(protocol, records)
    assert report['run_status_counts']['UNKNOWN'] == 2
    assert all(row['complete_pairs'] == 0 for row in report['comparisons'])
    assert any(row['excluded'].get('run_not_valid') == 1 for row in report['comparisons'])


def test_other_receiver_history_remains_unknown_with_finite_known_only_volume():
    plan = packet_plan()
    plan.scenario.config['science']['delivery']['receiver_id'] = 'another-receiver'
    _, result = infer(plan)
    assert result.metrics['known_usable_delivered_bytes'] == 0.
    assert science_check(result, 'synthetic-receiver')['status'] == 'UNKNOWN'


@pytest.mark.parametrize('status', ['INVALID', 'UNKNOWN', 'NOT_AVAILABLE'])
def test_declared_negative_estimator_outcomes_survive_even_with_identifiable_parameters(status):
    result = ScienceEvaluation(name='outcome', fidelity='laboratory',
        metrics={'identifiable': True}, inference={'status': status})
    assert science_check(result, 'laboratory-result')['status'] == status


def test_existing_rank_and_proxy_contracts_still_apply():
    result = ScienceEvaluation(name='legacy', fidelity='synthetic_geometric_vlbi', metrics={'identifiable': True})
    assert science_check(result, 'literal-result')['status'] == 'VALID'
    result.metrics['identifiable'] = False
    assert science_check(result, 'literal-result')['status'] == 'UNKNOWN'
    result.metrics['identifiable'] = True; result.fidelity = 'proxy'
    assert science_check(result, 'literal-result')['status'] == 'UNKNOWN'


def test_existing_eop_objective_policy_can_reject_an_otherwise_identifiable_result():
    result = ScienceEvaluation(name='rank-known', fidelity='synthetic_geometric_vlbi',
        metrics={'identifiable': True}, provenance={'eop_information_status': 'not_reached'})
    scenario = SimpleNamespace(config={'objectives': [{'source': 'science', 'metric': 'time_to_eop_information_threshold_s'}]})
    status = FisherScienceEngine().evaluation_status(scenario, result)
    check = science_check(result, 'saved-eop-result', evaluation_status=status)
    assert check['status'] == 'UNKNOWN' and check['reason'] == '0390_EOP_INFORMATION_THRESHOLD_NOT_REACHED'
