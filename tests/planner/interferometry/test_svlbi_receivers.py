"""Receiver selection changes explicit resource inputs and survives L2 repair."""
from copy import deepcopy
import json

import pytest

from planner.domain import ExperimentIntent
from planner.domain.plans import require_checked
from planner.errors import PlannerError
from planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
from planner.plugins.twin.spacecraft.spacecraft_resources import spacecraft_resource_trace
from planner.plugins.scheduler.spacecraft.program.downlink import apply_recording_bus
from tests.fixtures.interferometry import catalogue_demo_intent
from tests.planner.interferometry.test_svlbi_windows import TwinFixture


from planner.domain import TimeWindow, Action, ScheduleCandidate
from planner.plugins.scheduler.checker import check_schedule
from planner.plugins.twin.spacecraft.radio.receiver_modes import configure_receiver_mode
from tests.fixtures.interferometry import demo_intent
from tests.fixtures.spacecraft import demo_resources


def warm_start(candidate, gap=None):
    starts, previous = {}, 0.
    for goal in candidate.goals.get_items():
        if gap is None:
            starts[goal.name] = previous
            previous += goal.duration_s
        elif goal.kind == 'science_scan':
            starts[goal.name] = 1. + (goal.duration_s + gap) * goal.parameters['scan_index']
            starts[goal.parameters['service_goal_id']] = starts[goal.name] - 1.
        elif goal.kind == 'calibration_scan':
            last = candidate.goals.get(goal.parameters['calibrates_goal_ids'][-1])
            starts[goal.parameters['service_goal_id']] = starts[last.name] + last.duration_s
            starts[goal.name] = starts[goal.parameters['service_goal_id']] + 1.
    return check_schedule(ScheduleCandidate(name='literal-start', scenario=candidate.scenario.clone(),
        goals=candidate.goals.clone(), actions=[Action(name=g.name, goal_id=g.name, target_id=g.target_id,
            kind=g.kind, start_s=starts[g.name], duration_s=g.duration_s, resources=g.resources,
            parameters=deepcopy(g.parameters)) for g in candidate.goals.get_items()]))

def intent():
    """Четыре scan дают также переход через обязательную калибровку тройки."""
    source = demo_intent(scan_count=4, service_s=1.)
    source.scenario.horizon_s = 160.
    source.scenario.config['soap_payload']['simulation']['interval'] = 160.
    source.scenario.config['resources'] = demo_resources(160.)
    for goal in source.goals.get_items():
        goal.windows = [TimeWindow(name='free', start_s=0., end_s=160.)]
    for station in source.scenario.config['stations']:
        station['availability'] = [[0., 160.]]
    return source

def select_mode(source, index):
    return configure_receiver_mode(source, goal_ids=[goal.name for goal in source.goals.get_items()],
                                   mode=['low', 'high'][index])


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




@pytest.mark.parametrize('index', [0, 1])
def test_mode_roundtrip_gds_repair_and_physical_recording(index):
    source = configured()
    original = source.to_dict()
    candidate = select_mode(source, index)
    assert source.to_dict() == original
    assert ExperimentIntent.from_dict(json.loads(json.dumps(candidate.to_dict()))).to_dict() == candidate.to_dict()
    candidate.initial_schedule = warm_start(candidate)
    plan = GdsScheduler(TwinFixture()).plan(candidate)
    require_checked(plan)
    expected = ['low', 'high'][index]
    actions = [a for a in plan.actions if a.kind in {'science_scan', 'calibration_scan', 'service_scan'}]
    assert {a.parameters['receiver_mode'] for a in actions} == {expected}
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
    candidate = select_mode(source, 1)
    changed = candidate.goals.get(scan.name)
    assert changed.parameters['resource_demands'] == {'spacecraft': 1., 'recording-bus': 16e6}
    source.scenario.config['receiver_modes']['high']['recording_streams'] = []
    changed = select_mode(source, 1).goals.get(scan.name)
    assert changed.parameters['resource_demands'] == {'spacecraft': 1.}
    assert 'recording-bus' not in changed.resources


@pytest.mark.parametrize('change', ['missing_power', 'route', 'missing_band', 'unknown_band',
                                  'missing_provenance'])
def test_invalid_mode_is_rejected_before_search(change):
    source = configured()
    mode = source.scenario.config['receiver_modes']['high']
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
    with pytest.raises(PlannerError, match='RECEIVER_MODE_INVALID|DECISION_INVALID'):
        select_mode(source, 1)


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
    from tests.planner.interferometry.test_svlbi_calibration import TwinFixture as CalibratorTwin
    source = catalogue_input()
    candidate = select_mode(source, 1)
    plan = GdsScheduler(CalibratorTwin()).plan(candidate)
    require_checked(plan)
    cal = next(a for a in plan.actions if a.kind == 'calibration_scan')
    assert cal.parameters['bands'] == ['GP4']
    assert cal.parameters['additional_power_w'] == 17.
    assert cal.parameters['recording_streams'][0]['sample_rate_hz'] == 2e6








def test_visibility_mode_cannot_claim_science_without_recording():
    source = configured()
    source.scenario.profile.observation = 'visibility'
    source.scenario.config['receiver_modes']['low']['recording_streams'] = []
    with pytest.raises(PlannerError, match='RECEIVER_MODE_INVALID'):
        select_mode(source, 0)


@pytest.mark.parametrize('change', ['bands', 'recording_streams', 'additional_power_w', 'service_duration'])
def test_manual_edits_and_repaired_vector_recheck_physical_mode(change):
    from planner.plugins.scheduler.checker import check_schedule
    source = configured()
    plan = warm_start(select_mode(source, 1))
    if change == 'service_duration':
        next(a for a in plan.actions if a.kind == 'service_scan').duration_s += 1.
    else:
        target = next(a for a in plan.actions if a.kind == 'science_scan')
        target.parameters[change] = {'bands': ['GP3'], 'recording_streams': [], 'additional_power_w': 0.}[change]
    assert '0976_RECEIVER_MODE_MISMATCH' in {v.code for v in check_schedule(plan).violations}


def test_selected_band_reaches_full_ariadna_visibility_and_noise():
    import numpy as np
    from tests.planner.interferometry.svlbi_cases import scientific_execution
    from planner.plugins.science.svlbi import VisibilityObservationEngine
    execution = scientific_execution(station_count=1, scan_count=1)
    source = configured(ExperimentIntent(name='scientific-modes', scenario=execution.schedule.scenario,
                                         goals=execution.schedule.goals))
    for mode in source.scenario.config['receiver_modes'].values():
        mode['service_duration_s'] = 2.
    science = source.scenario.config['science']
    science['bands']['GP4'] = {**science['bands']['GP3'], 'frequency_hz': 230e9}
    science['spacecraft_sefd_jy']['GP4'] = 1500.
    datasets = []
    for index in (0, 1):
        candidate = select_mode(source, index)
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
