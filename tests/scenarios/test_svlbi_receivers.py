"""Receiver selection changes explicit resource inputs and survives L2 repair."""
from copy import deepcopy
import json

import pytest

from mission_planner.domain import ExperimentIntent, PlanEvaluation
from mission_planner.domain.plans import require_checked
from mission_planner.errors import PlannerError
from mission_planner.plugins.outer.optimization.nsga import DecisionCodec
from mission_planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
from mission_planner.plugins.twin.spacecraft.spacecraft_resources import spacecraft_resource_trace
from mission_planner.scenarios.spacecraft.spacecraft_downlink import apply_recording_bus
from mission_planner.scenarios.svlbi import catalogue_demo_intent
from scenarios.test_svlbi_count import warm_start
from scenarios.test_svlbi_count import count_spec
from scenarios.test_svlbi_timing import intent
from scenarios.test_svlbi_windows import TwinFixture


def modes():
    return {name: {'bands': [band], 'recording_streams': [
        {'band': band, 'representation': 'real', 'sample_rate_hz': rate,
         'bits_per_sample': 2, 'streams': 2, 'group_fractions': route}],
        'additional_power_w': power, 'service_power_w': 10., 'service_duration_s': duration,
        'provenance': {'kind': 'synthetic_contract_input'}}
        for name, band, rate, route, power, duration in (
            ('low', 'GP3', 2e6, [0., .5, .5, 0., 0., 0., 0.], 12., 1.),
            ('high', 'GP4', 4e6, [0., 0., 0., .5, .5, 0., 0.], 30., 2.))}


def configured(source=None):
    source = intent() if source is None else source
    source.scenario.config['receiver_modes'] = modes()
    for station in source.scenario.config['stations']:
        station['bands'] = ['GP3', 'GP4']
        station['sefd_jy']['GP4'] = 2500.
    return source


def spec(source):
    anchor = next(g.name for g in source.goals.get_items() if g.kind == 'science_scan')
    return {'kind': 'svlbi_receiver_mode', 'goal_id': anchor,
            'type': 'int', 'bounds': [0, 1], 'choices': ['low', 'high']}


@pytest.mark.parametrize('index', [0, 1])
def test_mode_roundtrip_gds_repair_and_physical_recording(index):
    source = configured()
    original = source.to_dict()
    codec = DecisionCodec(source, [spec(source)])
    candidate = codec.decode([index])
    assert source.to_dict() == original
    assert ExperimentIntent.from_dict(json.loads(json.dumps(candidate.to_dict()))).to_dict() == candidate.to_dict()
    candidate.initial_schedule = warm_start(candidate)
    plan = GdsScheduler(TwinFixture()).plan(candidate)
    require_checked(plan)
    expected = ['low', 'high'][index]
    actions = [a for a in plan.actions if a.kind in {'science_scan', 'calibration_scan', 'service_scan'}]
    assert {a.parameters['receiver_mode'] for a in actions} == {expected}
    assert codec.repaired([1 - index], PlanEvaluation(name='result', schedule=plan, feasible=True)).tolist() == [index]
    errors, trace, final = spacecraft_resource_trace(plan)
    assert not errors
    assert sum(final['storage_used_bytes']) == pytest.approx(50e6 * (index + 1))
    occupied = [i for i, value in enumerate(final['storage_used_bytes']) if value]
    assert occupied == ([1, 2] if index == 0 else [3, 4])
    assert any(row['load_w'] > 700. for row in trace)


def test_bus_rate_and_no_recording_mode_are_updated_without_touching_other_demands():
    source = configured()
    scan = next(g for g in source.goals.get_items() if g.kind == 'science_scan')
    scan.parameters['resource_demands'] = {'spacecraft': 1.}
    apply_recording_bus(scan, 'recording-bus')
    candidate = DecisionCodec(source, [spec(source)]).decode([1])
    changed = candidate.goals.get(scan.name)
    assert changed.parameters['resource_demands'] == {'spacecraft': 1., 'recording-bus': 16e6}
    source.scenario.config['receiver_modes']['high']['recording_streams'] = []
    changed = DecisionCodec(source, [spec(source)]).decode([1]).goals.get(scan.name)
    assert changed.parameters['resource_demands'] == {'spacecraft': 1.}
    assert 'recording-bus' not in changed.resources


@pytest.mark.parametrize('change', ['missing_power', 'route', 'missing_band', 'unknown_band',
                                  'missing_provenance', 'short_service', 'bad_choices', 'fractional_bounds'])
def test_invalid_mode_is_rejected_before_search(change):
    source = configured()
    mode, variable = source.scenario.config['receiver_modes']['high'], spec(source)
    if change == 'missing_power':
        del mode['additional_power_w']
    elif change == 'route':
        mode['recording_streams'][0]['group_fractions'] = [1., 0., 0., 0., 0., 0., 0.]
    elif change == 'missing_band':
        del mode['recording_streams'][0]['band']
    elif change == 'unknown_band':
        mode['bands'] = ['UNKNOWN']
    elif change == 'missing_provenance':
        mode['provenance'] = {}
    elif change == 'short_service':
        mode['service_duration_s'] = .5
    elif change == 'bad_choices':
        variable['choices'] = ['low', 'low']
    else:
        variable['bounds'] = [0., 1.]
    with pytest.raises(PlannerError, match='RECEIVER_MODE_INVALID|DECISION_INVALID'):
        DecisionCodec(source, [variable])


def catalogue_input():
    source = configured(catalogue_demo_intent())
    for mode in source.scenario.config['receiver_modes'].values():
        mode['service_duration_s'] = 2.
    cal = next(g for g in source.goals.get_items() if g.kind == 'calibration_scan')
    cal.parameters['calibration_request']['minimum_flux_jy']['GP4'] = 1.
    config = source.scenario.config['svlbi_calibration']
    for row in config['catalogue']['data']['sources']:
        row['measurements']['GP4'] = deepcopy(row['measurements']['GP3'])
    for contract in config['contracts'].values():
        contract['receiver_modes'] = {name: {key: deepcopy(mode[key]) for key in
            ('bands', 'recording_streams', 'additional_power_w', 'provenance')}
            for name, mode in source.scenario.config['receiver_modes'].items()}
        for variant in contract['receiver_modes'].values():
            variant['additional_power_w'] = 17.
            variant['recording_streams'][0]['sample_rate_hz'] /= 2
    return source


def test_catalogue_keeps_its_own_power_and_recording_for_selected_mode():
    from scenarios.test_svlbi_calibration import TwinFixture as CalibratorTwin
    source = catalogue_input()
    codec = DecisionCodec(source, [spec(source)])
    candidate = codec.decode([1])
    plan = GdsScheduler(CalibratorTwin()).plan(candidate)
    require_checked(plan)
    cal = next(a for a in plan.actions if a.kind == 'calibration_scan')
    assert cal.parameters['bands'] == ['GP4']
    assert cal.parameters['additional_power_w'] == 17.
    assert cal.parameters['recording_streams'][0]['sample_rate_hz'] == 2e6
    assert codec.repaired([0], PlanEvaluation(name='result', schedule=plan, feasible=True)).tolist() == [1]


def test_missing_calibrator_mode_or_invalid_recording_never_reuses_default_contract():
    source = catalogue_input()
    for contract in source.scenario.config['svlbi_calibration']['contracts'].values():
        del contract['receiver_modes']['high']
    with pytest.raises(PlannerError, match='RECEIVER_MODE_INVALID'):
        DecisionCodec(source, [spec(source)])
    source = catalogue_input()
    for contract in source.scenario.config['svlbi_calibration']['contracts'].values():
        contract['receiver_modes']['high']['recording_streams'][0]['group_fractions'] = [1., 0., 0., 0., 0., 0., 0.]
    with pytest.raises(PlannerError, match='RECEIVER_MODE_INVALID'):
        DecisionCodec(source, [spec(source)])


def test_count_composes_with_mode_independently_of_variable_order():
    source = configured()
    one = DecisionCodec(source, [count_spec(source), spec(source)]).decode([2, 1])
    two = DecisionCodec(source, [spec(source), count_spec(source)]).decode([1, 2])
    assert one.goals.to_dict() == two.goals.to_dict()
    assert all(g.parameters['receiver_mode'] == 'high' for g in one.goals.get_items())


def test_mode_cannot_change_protected_goals_or_compete_with_service_duration():
    source = configured()
    service = next(g for g in source.goals.get_items() if g.kind == 'service_scan')
    with pytest.raises(PlannerError, match='DECISION_INVALID'):
        DecisionCodec(source, [spec(source), {'kind': 'duration', 'goal_id': service.name, 'bounds': [1., 3.]}])
    source.scenario.config['locked_actions'] = [{'goal_id': service.name}]
    with pytest.raises(PlannerError, match='LOCKED_PLAN'):
        DecisionCodec(source, [spec(source)])


def test_visibility_mode_cannot_claim_science_without_recording():
    source = configured()
    source.scenario.profile.observation = 'visibility'
    source.scenario.config['receiver_modes']['low']['recording_streams'] = []
    with pytest.raises(PlannerError, match='RECEIVER_MODE_INVALID'):
        DecisionCodec(source, [spec(source)])


@pytest.mark.parametrize('change', ['bands', 'recording_streams', 'additional_power_w', 'service_duration'])
def test_manual_edits_and_repaired_vector_recheck_physical_mode(change):
    from mission_planner.plugins.scheduler.checker import check_schedule
    source = configured()
    codec = DecisionCodec(source, [spec(source)])
    plan = warm_start(codec.decode([1]))
    if change == 'service_duration':
        next(a for a in plan.actions if a.kind == 'service_scan').duration_s += 1.
    else:
        target = next(a for a in plan.actions if a.kind == 'science_scan')
        target.parameters[change] = {'bands': ['GP3'], 'recording_streams': [], 'additional_power_w': 0.}[change]
    assert 'RECEIVER_MODE_MISMATCH' in {v.code for v in check_schedule(plan).violations}
    with pytest.raises(PlannerError, match='REPAIRED_DECISION_MISSING'):
        codec.repaired([1], PlanEvaluation(name='changed', schedule=plan, feasible=True))


def test_selected_band_reaches_full_ariadna_visibility_and_noise():
    import numpy as np
    from scenarios.svlbi_cases import scientific_execution
    from mission_planner.plugins.science.svlbi import VisibilityObservationEngine
    execution = scientific_execution(station_count=1, scan_count=1)
    source = configured(ExperimentIntent(name='scientific-modes', scenario=execution.schedule.scenario,
                                         goals=execution.schedule.goals))
    for mode in source.scenario.config['receiver_modes'].values():
        mode['service_duration_s'] = 2.
    science = source.scenario.config['science']
    science['bands']['GP4'] = {**science['bands']['GP3'], 'frequency_hz': 230e9}
    science['spacecraft_sefd_jy']['GP4'] = 1500.
    codec = DecisionCodec(source, [spec(source)])
    datasets = []
    for index in (0, 1):
        candidate = codec.decode([index])
        run = execution.clone()
        run.schedule.scenario, run.schedule.goals = candidate.scenario, candidate.goals
        for action in run.schedule.actions:
            action.parameters = deepcopy(candidate.goals.get(action.goal_id).parameters)
        run.executed_actions = [action.clone() for action in run.schedule.actions]
        datasets.append(VisibilityObservationEngine().generate(run))
    for band, dataset in zip(('GP3', 'GP4'), datasets, strict=True):
        assert len(dataset.records) == 2
        assert {row['band'] for row in dataset.records} == {band}
        assert dataset.provenance['delay_model']['model'] == 'Interferometer_Delay_Model'
    np.testing.assert_allclose(datasets[1].arrays['uvw_lambda'], np.asarray(datasets[0].arrays['uvw_lambda']) * 2.3)
    assert datasets[0].arrays['covariance_jy2'] != datasets[1].arrays['covariance_jy2']
