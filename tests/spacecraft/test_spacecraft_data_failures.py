"""L3/L4: короткие FIFO и маски данных; без SOAP, сети и реальной миссии."""
from copy import deepcopy

import pytest

from mission_planner.domain import Action, DynamicConstraintFeedback, Goals, ObservationGoal, TwinRunResult, Violation
from mission_planner.errors import PlannerError
from mission_planner.plugins.science.spacecraft.spacecraft import SingleDishObservationEngine
from mission_planner.plugins.science.spacecraft.spacecraft_masks import usable_intervals
from mission_planner.plugins.twin.spacecraft.spacecraft_failures import apply_failures
from mission_planner.plugins.twin.spacecraft.spacecraft_failures import compile_failures
from mission_planner.plugins.twin.spacecraft.spacecraft_resources import spacecraft_resource_trace
from mission_planner.plugins.twin.spacecraft.spacecraft_trace_contract import violation_affects_observation
from spacecraft.test_spacecraft_resource_contracts import schedule
from spacecraft.test_single_dish_values import execution as sd_execution
from scenarios.svlbi_cases import scientific_plan as vlbi_plan
from scenarios.test_svlbi_sequence import execution as vlbi_execution
from mission_planner.plugins.science.svlbi import VisibilityObservationEngine


def recording(name, begin, end, bands=('GP3',), routes=None):
    """2 B/s на полосу, с явной маршрутизацией и известным ID происхождения."""
    routes = routes or [[1., 0., 0., 0., 0., 0., 0.]] * len(bands)
    return Action(name=name, goal_id=name, kind='point', target_id='source', start_s=begin, duration_s=end-begin,
        parameters={'bands': list(bands), 'produces_observations': True, 'partial_science_allowed': True,
            'recording_streams': [{'band': band, 'sample_rate_hz': 8., 'bits_per_sample': 2,
                'streams': 1, 'representation': 'real', 'group_fractions': route} for band, route in zip(bands, routes, strict=True)]})


def fault(kind='formatter_storage_group_failure', at=4., **extra):
    return {'type': kind, 'at_s': at, 'load_w': [{'start_s': 0., 'end_s': 6., 'value': 100.}], **extra}


def observe(plan, final):
    """Подтверждено только исполнение fixture; ресурсный итог взят из реального баланса."""
    plan.goals = Goals(name='goals')
    for action in plan.actions:
        if action.parameters.get('produces_observations'):
            plan.goals.add(ObservationGoal(name=action.goal_id, target_id=action.target_id, kind=action.kind,
                duration_s=action.duration_s, parameters=deepcopy(action.parameters)))
    result = TwinRunResult(name='fixture', schedule=plan, success=True,
        executed_actions=[a.clone() for a in plan.actions], final_state={'resources': final},
        feedback=DynamicConstraintFeedback(name='feedback'))
    return SingleDishObservationEngine().generate(result)


@pytest.mark.parametrize('quantum', [.5, 2.])
def test_fifo_failure_preserves_oldest_transmitted_prefix_and_loses_only_buffer_and_new_writes(quantum):
    plan = schedule()
    plan.scenario.config['resources']['integration_step_s'] = quantum
    plan.actions = [recording('old', 0., 2.), recording('new', 2., 6.),
        Action(name='read', goal_id='read', kind='downlink', target_id='ground', start_s=2., duration_s=4.,
            parameters={'channel_rates_bps': [8.], 'data_mode': 'independent', 'group_fractions': [1., 0., 0., 0., 0., 0., 0.]})]
    original = plan.to_dict()
    variant = plan.clone()
    apply_failures(variant, [fault(group_indices=[0])])
    errors, rows, final = spacecraft_resource_trace(variant)
    assert not errors and plan.to_dict() == original
    assert sum(row['sent_bytes'][0] for row in rows) == 2.
    assert final['storage_used_bytes'][0] == 0.
    assert final['storage_lost_buffered_bytes'][0] == 6.
    assert final['storage_lost_unwritten_bytes'][0] == 4.
    assert final['storage_disabled_groups'] == [0]
    assert final['memory_free_bytes'] == sum(variant.scenario.config['resources']['storage']['capacity_bytes'][1:])
    losses = final['data_loss_intervals']
    assert usable_intervals(variant, variant.actions[0], 'GP3', losses=losses) == [[0., 1.]]
    assert usable_intervals(variant, variant.actions[1], 'GP3', losses=losses) == []
    data = observe(variant, final)
    assert [r['exposure_s'] for r in data.records] == [1., 0.]
    assert [r['executed_exposure_s'] for r in data.records] == [2., 4.]
    assert data.provenance['observation_assessment']['usable_exposure_s'] == 1.
    # 4 s штатной нагрузки и 2 s явно заданного полного потребления после отказа.
    assert final['battery_charge_ah'] == pytest.approx(60 + (2000*6 - (280+1248)*4 - 100*2)/(28*3600))


def test_fifo_simultaneous_streams_share_time_prefix_without_losing_healthy_ssd_group():
    plan = schedule()
    plan.actions = [recording('multi', 0., 6., ('GP2', 'GP4', 'GP5'),
        [[1., 0., 0., 0., 0., 0., 0.], [1., 0., 0., 0., 0., 0., 0.], [0., 1., 0., 0., 0., 0., 0.]])]
    plan.actions.append(Action(name='read', goal_id='read', kind='downlink', target_id='', start_s=0., duration_s=6.,
        parameters={'channel_rates_bps': [16.], 'data_mode': 'independent', 'group_fractions': [1., 0., 0., 0., 0., 0., 0.]}))
    apply_failures(plan, [fault(at=2., group_indices=[0])])
    errors, rows, final = spacecraft_resource_trace(plan)
    assert not errors and sum(row['sent_bytes'][0] for row in rows) == 4.
    assert final['storage_lost_buffered_bytes'][0] == 4.
    assert final['storage_lost_unwritten_bytes'][0] == 16.
    assert final['storage_used_bytes'][1] == 12.
    data = observe(plan, final)
    assert data.records[0]['bands'] == [
        {'band': 'GP2', 'intervals_s': [[0., 1.]]}, {'band': 'GP4', 'intervals_s': [[0., 1.]]},
        {'band': 'GP5', 'intervals_s': [[0., 6.]]}]
    assert data.records[0]['exposure_s'] == 1.  # Не среднее трёх полос.


@pytest.mark.parametrize('kind,extra,expected', [
    ('cryocooler_failure', {}, [12., 4., 4.]),
    ('one_receiver_group_failure', {'band': 'GP4'}, [12., 4., 12.]),
])
def test_powered_off_receivers_stop_only_their_recording_and_keep_healthy_band(kind, extra, expected):
    plan = schedule()
    routes = [[float(i == j) for j in range(7)] for i in range(3)]
    plan.actions = [recording('multi', 0., 6., ('GP2', 'GP4', 'GP5'), routes)]
    apply_failures(plan, [fault(kind, at=2., **extra)])
    errors, rows, final = spacecraft_resource_trace(plan)
    assert not errors and final['storage_used_bytes'][:3] == expected
    assert rows[0]['load_w'] == 280 + 3060 and rows[1]['load_w'] == 100.
    assert rows[1]['formatter_power_w'] is None
    assert rows[1]['cryocooler_available'] == (kind != 'cryocooler_failure')
    data = observe(plan, final)
    assert data.records[0]['bands'][0] == {'band': 'GP2', 'intervals_s': [[0., 6.]]}
    assert data.records[0]['bands'][1] == {'band': 'GP4', 'intervals_s': [[0., 2.]]}
    assert data.records[0]['science_completion'] == pytest.approx(1/3)


def test_fifo_initial_bytes_have_no_invented_observation_id_and_adjacent_chunks_merge():
    plan = schedule()
    resources = plan.scenario.config['resources']
    resources['storage']['fifo_tracking'] = True
    resources['storage']['initial_used_bytes'][0] = 3.
    resources['integration_step_s'] = .25
    plan.actions = [recording('scan', 0., 6.)]
    _, _, state = spacecraft_resource_trace(plan)
    assert len(state['storage_lineage'][0]) == 2  # Исходные байты + один интервал, не 24 отсчёта.
    apply_failures(plan, [fault(at=2., group_indices=[0])])
    _, _, state = spacecraft_resource_trace(plan)
    assert state['storage_lost_initial_bytes'][0] == 3.
    assert state['storage_lost_buffered_bytes'][0] == 7.
    assert {row['action_id'] for row in state['data_loss_intervals']} == {'scan'}


@pytest.mark.parametrize('change', [{'load_w': []}, {'group_indices': [-1]}, {'group_indices': [True]},
    {'group_indices': [0, 0]}, {'at_s': float('nan')}, {'at_s': 6.}, {'unexpected': 1}])
def test_hardware_inputs_are_explicit_and_invalid_event_does_not_mutate_plan(change):
    plan = schedule(); before = plan.to_dict()
    with pytest.raises(PlannerError):
        compile_failures(plan.scenario, [fault(group_indices=[0]) | change], schedule=plan)
    assert plan.to_dict() == before


def test_ambiguous_multiband_recording_is_rejected_before_running_balance():
    plan = schedule(); plan.actions = [recording('mixed', 0., 6., ('GP2', 'GP4'))]
    del plan.actions[0].parameters['recording_streams'][0]['band']
    with pytest.raises(PlannerError, match='STORAGE_LINEAGE_INPUT_MISSING'):
        compile_failures(plan.scenario, [fault(group_indices=[0])], schedule=plan)


def test_scan_and_source_masks_leave_physical_execution_unchanged():
    run = sd_execution()
    apply_failures(run.schedule, [{'type': 'scan_failed', 'goal_ids': ['g0']},
        {'type': 'target_unavailable', 'source_ids': ['source'], 'start_s': 5., 'end_s': 6.}])
    before = run.to_dict()
    data = SingleDishObservationEngine().generate(run)
    assert [row['exposure_s'] for row in data.records] == [0., 1., 2.]
    assert [row['science_completion'] for row in data.records] == [0., .25, 0.]
    assert run.to_dict() == before


def test_calibration_data_loss_excludes_dependent_vlbi_but_does_not_delete_actions():
    plan = vlbi_plan(); cal = plan.actions[-1]
    apply_failures(plan, [{'type': 'calibrator_unavailable', 'source_ids': [cal.target_id],
                          'start_s': cal.start_s + 1., 'end_s': cal.get_end_s()}])
    run = vlbi_execution(plan)
    before = len(run.executed_actions)
    data = VisibilityObservationEngine().generate(run)
    assert not data.records and len(run.executed_actions) == before and run.success
    assert data.provenance['observation_assessment']['success'] is False


def test_partial_vlbi_scan_uses_actual_integration_for_radiometer_noise():
    plan = vlbi_plan(); scan = plan.actions[1]
    apply_failures(plan, [{'type': 'target_unavailable', 'source_ids': [scan.target_id],
        'start_s': scan.start_s + 1., 'end_s': scan.get_end_s() - 1.}])
    data = VisibilityObservationEngine().generate(vlbi_execution(plan))
    assert data.provenance['delay_model']['model'] == 'Interferometer_Delay_Model'
    assert data.provenance['delay_model']['orbit_coverage']['extrapolation'] is False
    rows = [r for r in data.records if r['scan_id'] == scan.name]
    assert rows and all(r['coherent_integration_s'] == 1. for r in rows)
    assert all(r['end_s'] <= scan.start_s + 1. or r['start_s'] >= scan.get_end_s() - 1. for r in rows)
    from mission_planner.plugins.science.svlbi import baseline_noise_jy
    config = plan.scenario.config
    for row in rows:
        station = next(s for s in config['stations'] if s['station_id'] == row['ground_station_id'])
        band = config['science']['bands'][row['band']]
        assert row['sigma_visibility'] == pytest.approx(baseline_noise_jy(
            config['science']['spacecraft_sefd_jy'][row['band']], station['sefd_jy'][row['band']],
            band['bandwidth_hz'], 1., band['correlator_efficiency']))
    assert data.provenance['observation_assessment']['usable_exposure_s'] == 22.


def test_failed_downlink_does_not_invalidate_simultaneous_onboard_recording():
    action = recording('scan', 0., 6.)
    error = Violation(name='link', code='DOWNLINK_NOT_VISIBLE', message='fixture', time_range=[0., 6.], activity_ids=['link'])
    assert not violation_affects_observation(error, action)
    error.code = 'BATTERY_CRITICAL'
    assert violation_affects_observation(error, action)


def test_simultaneous_hardware_faults_require_joint_power_state():
    plan = schedule()
    events = [fault('cryocooler_failure', at=2.), fault(at=2., group_indices=[0])]
    compile_failures(plan.scenario, events)
    events[1]['load_w'][0]['value'] = 99.
    with pytest.raises(PlannerError, match='SPACECRAFT_FAULT_INVALID'):
        compile_failures(plan.scenario, events)


def test_generic_ensemble_uses_observer_exposure_hook_without_new_scenario_branch():
    from application.test_science_degradation import fixture
    from application.test_science_degradation import configuration
    from mission_planner.plugins.twin.uncertainty import assess_ensemble
    plan, registry = fixture()
    observer = registry.resolve('observation', plan.scenario)
    observer.observation_assessment = lambda execution, data: {
        'success': execution.schedule.scenario.config['offset_s'] == 0.,
        'usable_exposure_s': 1. if execution.schedule.scenario.config['offset_s'] == 0. else .25}
    result = assess_ensemble(plan, registry, configuration())
    assert result['success_probability'] == .75
    assert result['cvar_exposure_loss'] == .75
    assert result['samples'][1]['execution_success'] is True
    assert result['samples'][1]['observation_success'] is False
    assert 'OBSERVATION_DATA_UNAVAILABLE' in result['samples'][1]['failure_modes']


def test_mission_masks_and_ssd_losses_translate_to_fixed_session_clock():
    from scenarios.test_fixed_svlbi_sessions import inputs
    from scenarios.test_fixed_svlbi_sessions import refined
    from mission_planner.scenarios.spacecraft.spacecraft_sessions import import_fixed_session
    from mission_planner.plugins.science.spacecraft.spacecraft_mission import MissionObservationEngine
    from mission_planner.plugins.scheduler.checker import check_schedule
    mission, source = inputs(science=True)
    _, run = refined(import_fixed_session(mission, source, session_id='session-one', name='imported'))
    scans = [a for a in run.schedule.actions if a.kind == 'science_scan']
    first, second = scans[:2]
    apply_failures(run.schedule, [{'type': 'target_unavailable', 'source_ids': [first.target_id],
        'start_s': first.start_s, 'end_s': first.get_end_s()}])
    # Данные другого скана уже утрачены в FIFO на общей временной оси.
    run.final_state['resources'] = {'data_loss_intervals': [{'action_id': second.name, 'band': 'GP3',
        'start_s': second.start_s, 'end_s': second.get_end_s(), 'reason': 'buffer_destroyed', 'group_index': 0}]}
    run.schedule = check_schedule(run.schedule, revalidate_block_configuration=True)
    before = run.to_dict()
    from mission_planner.app.registry import default_registry
    data = MissionObservationEngine(default_registry()).generate(run)
    svlbi = data.arrays['svlbi_sessions']['session-one']
    assert {r['scan_id'] for r in svlbi['records']} == {scans[2].name}
    assert svlbi['provenance']['observation_assessment']['usable_exposure_s'] == 10.
    assert data.provenance['observation_assessment']['usable_exposure_s'] == 13.
    assert data.arrays['single_dish']['records'][0]['science_completion'] == 1.
    assert run.to_dict() == before


def test_abort_snapshot_does_not_import_future_ssd_loss_or_forget_failed_downlink():
    from application.test_routine_conditions import spacecraft_result
    from application.test_routine_conditions import rule
    from mission_planner.plugins.twin.spacecraft.spacecraft_routine_monitor import monitor_spacecraft
    plan, run = spacecraft_result(rule())  # Abort at t=2, exactly on resource grid.
    config = schedule().scenario.config['resources']
    plan.scenario.config['resources'] = config
    plan.scenario.config['soap_payload'] = {}
    plan.scenario.sandbox = True
    plan.scenario.config['hardware_failures'] = [fault(at=3., group_indices=[0])]
    plan.actions[0].parameters.update(recording('before', 0., 1.).parameters)
    plan.actions.append(Action(name='bad-link', goal_id='bad-link', kind='downlink', target_id='', start_s=0., duration_s=4.,
        parameters={'channel_rates_bps': [800.], 'data_mode': 'independent', 'group_fractions': [1., 0., 0., 0., 0., 0., 0.]}))
    plan.goals.add(ObservationGoal(name='bad-link', kind='downlink', target_id='', duration_s=4.,
                                  parameters=deepcopy(plan.actions[-1].parameters)))
    errors, rows, final = spacecraft_resource_trace(plan, failed_downlinks=['bad-link'])
    assert not errors and final['data_loss_intervals']
    run.schedule = plan.clone()
    run.final_state['resources'] = final
    run.feedback.resource_profiles = rows
    run.provenance['failed_downlinks'] = ['bad-link']
    stopped = monitor_spacecraft(plan, run)
    saved = stopped.final_state['resources']
    assert stopped.final_state['time_s'] == 2.
    assert saved['data_loss_intervals'] == [] and saved['storage_disabled_groups'] == []
    assert saved['storage_used_bytes'][0] == 2.
    assert saved['storage_lineage'][0][0]['contributors'][0][:2] == ('before', 'GP3')


def test_known_unplaced_optional_goal_failure_has_no_effect_on_other_observations():
    run = sd_execution()
    before = SingleDishObservationEngine().generate(run)
    apply_failures(run.schedule, [{'type': 'scan_failed', 'goal_ids': ['g3']}])
    after = SingleDishObservationEngine().generate(run)
    assert after.records == before.records
    with pytest.raises(PlannerError, match='OBSERVATION_FAULT_INVALID'):
        compile_failures(run.schedule.scenario, [{'type': 'scan_failed', 'goal_ids': ['absent']}], schedule=run.schedule)


@pytest.mark.parametrize('assessment', [[], {'success': True, 'usable_exposure_s': 99.},
    {'success': True, 'usable_exposure_s': float('nan')}, {'success': 1, 'usable_exposure_s': 1.}])
def test_invalid_observer_contract_is_not_counted_as_random_hardware_failure(assessment):
    from application.test_science_degradation import fixture
    from application.test_science_degradation import configuration
    from mission_planner.plugins.twin.uncertainty import assess_ensemble
    plan, registry = fixture()
    registry.resolve('observation', plan.scenario).observation_assessment = lambda execution, data: assessment
    with pytest.raises(PlannerError, match='EXPOSURE_CONTRACT_INVALID'):
        assess_ensemble(plan, registry, configuration())


@pytest.mark.parametrize('selector', ['scan_ids', 'goal_ids'])
def test_imported_source_data_masks_follow_remapped_identifiers(selector):
    from scenarios.test_fixed_svlbi_sessions import inputs
    from scenarios.test_fixed_svlbi_sessions import refined
    from scenarios.test_fixed_svlbi_sessions import TwinFixture
    from mission_planner.scenarios.spacecraft.spacecraft_sessions import import_fixed_session
    from mission_planner.plugins.science.spacecraft.spacecraft_mission import MissionObservationEngine
    from mission_planner.plugins.scheduler.checker import check_schedule
    mission, source = inputs(science=True)
    scan = next(a for a in source.actions if a.kind == 'science_scan')
    identifier = scan.name if selector == 'scan_ids' else scan.goal_id
    apply_failures(source, [{'type': 'scan_failed', selector: [identifier]}])
    source = check_schedule(source, dynamics=True, spacecraft_twin=TwinFixture())
    _, run = refined(import_fixed_session(mission, source, session_id='session-one', name='imported'))
    before = run.to_dict()
    from mission_planner.app.registry import default_registry
    data = MissionObservationEngine(default_registry()).generate(run)
    rows = data.arrays['svlbi_sessions']['session-one']['records']
    placed = run.schedule.blocks[0].action_map[scan.name]
    assert rows and placed not in {row['scan_id'] for row in rows}
    assert data.arrays['svlbi_sessions']['session-one']['provenance']['observation_assessment']['usable_exposure_s'] == 20.
    assert run.to_dict() == before


def test_hardware_fault_never_treats_missing_recording_model_as_zero_rate():
    plan = schedule(); plan.actions = [recording('observation', 0., 6.)]
    del plan.actions[0].parameters['recording_streams']
    with pytest.raises(PlannerError, match='STORAGE_LINEAGE_INPUT_MISSING'):
        compile_failures(plan.scenario, [fault(group_indices=[0])], schedule=plan)
    plan.actions[0].parameters['recording_streams'] = []
    compile_failures(plan.scenario, [fault(group_indices=[0])], schedule=plan)
