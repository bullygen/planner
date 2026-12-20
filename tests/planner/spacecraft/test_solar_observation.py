"""Resource execution -> seeded scalar observations -> event and delivery metrics."""

from copy import deepcopy
from types import SimpleNamespace

import numpy as np
import pytest
from tests.planner.spacecraft.test_packet_observation import resource_execution
from tests.planner.spacecraft.test_payload_resources import payload_plan
from tests.planner.spacecraft.test_solar_events import context
from tests.planner.spacecraft.test_solar_events import event
from tests.planner.spacecraft.test_solar_events import set_parameter

from planner import MissionPlanner
from planner.domain import MissionProject, ObservationGoal
from planner.errors import PlannerError
from planner.plugins.science.spacecraft.solar_events import SolarEventScienceEngine
from planner.plugins.science.spacecraft.solar_observation import SolarObservationEngine


def solar_plan():
    plan, _ = payload_plan()
    action = plan.actions[0]
    plan.goals.add(ObservationGoal(name=action.goal_id, target_id=action.target_id, kind=action.kind,
        duration_s=action.duration_s, parameters=deepcopy(action.parameters)))
    config = context()
    config.update(end_s=6., events=[event('flare', .5, 1.5)])
    template = config['parameter_registry']['parameters'][0]
    for name, quantity, unit, value in [('baseline', 'irradiance', 'W/m2', 2.), ('peak', 'irradiance', 'W/m2', 10.),
            ('sigma', 'irradiance', 'W/m2', 0.), ('noise_reference', 'time', 's', 1.)]:
        config['parameter_registry']['parameters'].append({**template, 'parameter_id': name, 'label': name,
                                                         'quantity': quantity, 'unit': unit, 'value': value})
    plan.snapshot.profile.observation = 'solar_observation'
    plan.snapshot.profile.science = 'solar_events'
    plan.snapshot.config['science'] = {'solar': {'schema_version': 'solar-observer-1.0', 'context': config,
        'source_model': {'kind': 'piecewise_constant_white_gaussian', 'target_id': 'fixture', 'band': 'EUV',
            'receiver_id': 'earth', 'noise_sigma_parameter': 'sigma', 'noise_reference_exposure_parameter': 'noise_reference',
            'signal_segments': [{'start_s': 0., 'end_s': .5, 'value_parameter': 'baseline'},
                                {'start_s': .5, 'end_s': 1.5, 'value_parameter': 'peak'},
                                {'start_s': 1.5, 'end_s': 6., 'value_parameter': 'baseline'}],
            'source_ref': 'analytic-lightcurve', 'assumptions': 'Scalar mean irradiance with known independent white noise; no image or flight model'}}}
    return plan


def generate(plan, seed=42):
    return SolarObservationEngine().generate(resource_execution(plan), seed=seed)


def test_public_resource_synthesis_inference_has_exact_signal_and_delivered_delay():
    twin = resource_execution(solar_plan()); original = twin.to_dict()
    planner = MissionPlanner(MissionProject(name='solar-control')); planner.project.add_item(twin)
    data = planner.synthesize(twin)
    result = planner.infer(data)
    assert data.records[0]['signal'] == 6.
    assert data.records[0]['received_at_s'] == 4.
    assert result.metrics['science_detectable_fraction'] == 1.
    assert result.metrics['delivered_event_fraction'] == 1.
    assert result.metrics['mean_first_delivered_detection_delay_s'] == 4.5
    assert result.fidelity == 'synthetic_scalar_lightcurve'
    assert not result.provenance['hardware_certified']
    assert twin.to_dict() == original


def test_source_measurements_do_not_read_truth_event_labels_or_response_threshold():
    plan = solar_plan(); original = generate(plan)
    config = plan.snapshot.config['science']['solar']['context']
    config['events'] = [event('different-label', 4., 5.)]
    set_parameter(config, 'threshold', 100.)
    repeat = generate(plan)
    assert repeat.records[0]['signal'] == original.records[0]['signal']
    assert repeat.provenance['measurement_diagnostics'] == original.provenance['measurement_diagnostics']
    assert SolarEventScienceEngine().infer(repeat).metrics['science_detectable_fraction'] == 0.


def test_noisy_measurement_is_reproducible_and_independent_of_downlink_changes():
    plan = solar_plan(); set_parameter(plan.snapshot.config['science']['solar']['context'], 'sigma', 2.)
    first = generate(plan, seed=8)
    plan.actions[1].start_s = 3.; plan.actions[1].duration_s = 3.
    second = generate(plan, seed=8)
    assert first.records[0]['signal'] == second.records[0]['signal']
    assert first.records[0]['received_at_s'] == 4. and second.records[0]['received_at_s'] == 5.
    assert generate(plan, seed=9).records[0]['signal'] != first.records[0]['signal']


def test_white_noise_ensemble_matches_the_declared_exposure_variance():
    plan = solar_plan(); set_parameter(plan.snapshot.config['science']['solar']['context'], 'sigma', 2.)
    twin = resource_execution(plan); engine = SolarObservationEngine()
    values = [engine.generate(twin, seed=seed).records[0]['signal'] for seed in range(128)]
    assert np.mean(values) == pytest.approx(6., abs=.35)
    assert np.var(values, ddof=1) == pytest.approx(2., rel=.35)


def test_removed_exposure_is_not_filled_with_peak_source_signal():
    plan = solar_plan()
    plan.goals.get('observe').parameters['partial_science_allowed'] = True
    plan.snapshot.config['observation_failures'] = [{'type': 'target_unavailable', 'source_ids': ['fixture'], 'start_s': .5, 'end_s': 1.5}]
    data = generate(plan)
    assert data.records[0]['intervals_s'] == [[0., .5], [1.5, 2.]]
    assert data.records[0]['signal'] == 2. and data.records[0]['usable']
    assert SolarEventScienceEngine().infer(data).metrics['science_detectable_fraction'] == 0.
    plan.goals.get('observe').parameters['partial_science_allowed'] = False
    data = generate(plan)
    assert data.records[0]['usable'] is False and data.records[0]['signal'] is None


@pytest.mark.parametrize('missing', ['source_gap', 'noise', 'source_value'])
def test_unknown_source_or_noise_cannot_become_a_negative_detection(missing):
    plan = solar_plan(); config = plan.snapshot.config['science']['solar']
    if missing == 'source_gap':
        config['source_model']['signal_segments'][1]['end_s'] = 1.
    else:
        set_parameter(config['context'], 'sigma' if missing == 'noise' else 'peak', None)
    data = generate(plan); result = SolarEventScienceEngine().infer(data)
    assert data.records[0]['signal'] is None and data.records[0]['usable']
    assert result.metrics['structural_coverage_fraction'] == 1.
    assert result.metrics['science_detectable_fraction'] is None
    assert result.inference['status'] == 'UNKNOWN'


def test_missing_transport_clock_preserves_detection_but_not_delivered_metrics():
    plan = solar_plan(); del plan.snapshot.config['resources']['storage']['delivery_clock']
    data = generate(plan); result = SolarEventScienceEngine().infer(data)
    assert data.records[0]['delivery_status'] == 'UNKNOWN'
    assert result.metrics['science_detectable_fraction'] == 1.
    assert result.metrics['delivered_event_fraction'] is None
    assert result.metrics['mean_first_delivered_detection_delay_s'] is None


def test_delivery_processing_after_horizon_cannot_count_as_available():
    plan = solar_plan(); set_parameter(plan.snapshot.config['science']['solar']['context'], 'processing_delay', 3.)
    result = SolarEventScienceEngine().infer(generate(plan))
    assert result.metrics['science_detectable_fraction'] == 1.
    assert result.metrics['delivered_event_fraction'] == 0.


def test_failed_execution_history_is_not_promoted_by_good_measurements():
    twin = resource_execution(solar_plan()); twin.success = False
    result = SolarEventScienceEngine().infer(SolarObservationEngine().generate(twin))
    assert result.metrics['science_detectable_fraction'] is None


def test_memory_and_cancellation_checks_precede_sampling(monkeypatch):
    plan = solar_plan(); plan.snapshot.config['science']['solar']['context']['memory_budget_bytes'] = 1
    twin = resource_execution(plan)
    monkeypatch.setattr('planner.plugins.science.spacecraft.solar_observation.np.random.default_rng',
                        lambda *args: pytest.fail('No random draw before admission'))
    with pytest.raises(PlannerError, match='SCIENCE_MEMORY_BUDGET'):
        SolarObservationEngine().generate(twin)
    del twin.schedule.snapshot.config['science']['solar']['context']['memory_budget_bytes']
    def cancelled():
        raise RuntimeError('cancelled')
    engine = SolarObservationEngine(); engine.bind_run_control(SimpleNamespace(check=cancelled))
    with pytest.raises(RuntimeError, match='cancelled'):
        engine.generate(twin)
