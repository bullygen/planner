"""Передача данных: шестисекундные балансы и короткие синтетические visibility."""
from copy import deepcopy

import pytest

from mission_planner.domain import Action
from mission_planner.errors import PlannerError
from mission_planner.plugins.twin.spacecraft.spacecraft_failures import apply_failures
from mission_planner.plugins.twin.spacecraft.spacecraft_failures import compile_failures
from mission_planner.plugins.twin.spacecraft.spacecraft_resources import spacecraft_resource_trace
from mission_planner.plugins.science.spacecraft.spacecraft_masks import usable_intervals
from mission_planner.scenarios.spacecraft.spacecraft_downlink import paired_downlinks
from spacecraft.test_spacecraft_resource_contracts import schedule
from spacecraft.test_spacecraft_data_failures import recording
from spacecraft.test_spacecraft_data_failures import fault


def links(mode='independent', stations=('ground-x', 'ground-y')):
    plan = schedule()
    plan.goals = paired_downlinks('send', start_s=0., end_s=6.,
        ground_links=[{'station_id': station} for station in stations],
        group_fractions=[1., 0., 0., 0., 0., 0., 0.], additional_power_w=[2., 3.], bus_resource='bus', data_mode=mode)
    plan.actions = [Action(name=g.name, goal_id=g.name, kind=g.kind, target_id='', start_s=0., duration_s=6.,
        resources=g.resources, parameters=deepcopy(g.parameters)) for g in plan.goals.get_items()]
    plan.scenario.config['resources']['storage']['initial_used_bytes'][0] = 2e9
    return plan


def outage(ids, start=1., end=3.):
    return {'type': 'ground_station_unavailable', 'station_ids': ids, 'start_s': start, 'end_s': end}


@pytest.mark.parametrize('mode,sent', [('independent', 450e6), ('duplicate', 300e6)])
def test_timed_channels_stop_at_exact_boundaries_and_duplicate_survives_on_other_channel(mode, sent):
    plan = links(mode); before = plan.to_dict()
    variant = plan.clone()
    apply_failures(variant, [fault('downlink_a_failure', at=2.), fault('downlink_b_failure', at=4.)])
    errors, rows, final = spacecraft_resource_trace(variant)
    assert not errors and plan.to_dict() == before
    assert sum(row['sent_bytes'][0] for row in rows) == sent
    assert final['storage_used_bytes'][0] == 2e9 - sent
    assert sum(row['downlink_a_bytes'] for row in rows) == 150e6
    assert sum(row['downlink_b_bytes'] for row in rows) == 300e6
    assert [[d['status'] for d in row['downlink_states']] for row in rows] == [
        ['active', 'active'], ['unavailable', 'active'], ['unavailable', 'unavailable']]
    assert rows[1]['downlink_states'][0]['channels'][0]['reason'] == 'transmitter_powered_off'
    assert final['battery_charge_ah'] == pytest.approx(60+(2000*6-285*2-100*4)/(28*3600))


@pytest.mark.parametrize('mode,sent', [('independent', 10.), ('duplicate', 6.)])
def test_combined_channel_binding_uses_ids_instead_of_assuming_array_order(mode, sent):
    plan = schedule()
    plan.scenario.config['resources']['storage']['initial_used_bytes'][0] = 20.
    plan.actions = [Action(name='both', goal_id='both', kind='downlink_dual', target_id='', start_s=0., duration_s=6.,
        parameters={'channel_ids': ['b', 'a'], 'channel_rates_bps': [8., 16.], 'data_mode': mode,
                    'group_fractions': [1., 0., 0., 0., 0., 0., 0.]})]
    apply_failures(plan, [fault('downlink_a_failure', at=2.)])
    errors, rows, final = spacecraft_resource_trace(plan)
    assert not errors and sum(row['sent_bytes'][0] for row in rows) == sent
    assert sum(row['downlink_a_bytes'] for row in rows) == (4. if mode == 'independent' else 2.)
    assert sum(row['downlink_b_bytes'] for row in rows) == 6.
    assert final['downlink_states'][0]['status'] == 'degraded'
    assert [row['status'] for row in final['downlink_states'][0]['channels']] == ['active', 'unavailable']


def test_channel_failure_changes_fifo_loss_without_erasing_earlier_delivered_prefix():
    plan = schedule()
    plan.actions = [recording('scan', 0., 6.), Action(name='a', goal_id='a', kind='downlink_a', target_id='', start_s=0., duration_s=6.,
        parameters={'channel_rates_bps': [8.], 'data_mode': 'independent', 'group_fractions': [1., 0., 0., 0., 0., 0., 0.]})]
    apply_failures(plan, [fault('downlink_a_failure', at=2.), fault(at=4., group_indices=[0])])
    errors, rows, final = spacecraft_resource_trace(plan)
    assert not errors and sum(row['sent_bytes'][0] for row in rows) == 2.
    assert final['storage_lost_buffered_bytes'][0] == 6.
    assert final['storage_lost_unwritten_bytes'][0] == 4.
    assert usable_intervals(plan, plan.actions[0], 'GP3', losses=final['data_loss_intervals']) == [[0., 1.]]


@pytest.mark.parametrize('mode,station_ids,sent', [
    ('independent', ['ground-x'], 750e6), ('duplicate', ['ground-x'], 450e6),
    ('independent', ['ground-x', 'ground-y'], 600e6), ('duplicate', ['ground-x', 'ground-y'], 300e6),
])
def test_station_outage_is_temporary_and_keeps_both_onboard_power_loads(mode, station_ids, sent):
    plan = links(mode)
    apply_failures(plan, [outage(station_ids)])
    errors, rows, final = spacecraft_resource_trace(plan)
    assert not errors and sum(row['sent_bytes'][0] for row in rows) == sent
    assert sum(row['downlink_a_bytes'] for row in rows) == 300e6
    assert sum(row['downlink_b_bytes'] for row in rows) == (300e6 if 'ground-y' in station_ids else 450e6)
    assert all(row['load_w'] == 285. for row in rows)
    assert [row['time_s'] for row in rows] == [1., 2., 3., 4., 6.]
    assert final['downlink_states'][0]['status'] == 'active'
    assert rows[1]['downlink_states'][0]['channels'][0]['reason'] == 'ground_station_unavailable'


@pytest.mark.parametrize('change', [{'channel_ids': ['a', 'a']}, {'channel_ids': ['unknown', 'b']},
    {'channel_ids': ['a']}, {}])
def test_ambiguous_dual_channel_configuration_is_rejected_before_mutation(change):
    plan = links()
    plan.actions[0].kind = 'downlink_dual'
    plan.actions[0].parameters.pop('channel_ids')
    plan.actions[0].parameters['channel_rates_bps'] = [8., 8.]
    plan.actions[0].parameters.update(change)
    before = plan.to_dict()
    with pytest.raises(PlannerError, match='DOWNLINK_CHANNEL_BINDING'):
        compile_failures(plan.scenario, [fault('downlink_a_failure')], schedule=plan)
    assert plan.to_dict() == before


def test_station_binding_must_be_known_and_unique_even_for_a_single_rate():
    plan = links()
    with pytest.raises(PlannerError, match='STATION_FAULT_INVALID'):
        compile_failures(plan.scenario, [outage(['missing'])], schedule=plan)
    del plan.actions[0].parameters['ground_links'][0]['station_id']
    with pytest.raises(PlannerError, match='DOWNLINK_STATION_BINDING_MISSING'):
        compile_failures(plan.scenario, [outage(['ground-y'])], schedule=plan)


def test_station_outage_reduces_only_its_vlbi_baselines_and_invalidates_its_calibration():
    from scenarios.svlbi_cases import scientific_plan
    from scenarios.test_svlbi_sequence import execution
    from mission_planner.plugins.science.svlbi import VisibilityObservationEngine
    schedule = scientific_plan(); observer = VisibilityObservationEngine()
    station = schedule.scenario.config['stations'][0]['station_id']
    calibration = schedule.actions[-1]
    nominal = observer.generate(execution(schedule))
    apply_failures(schedule, [outage([station], calibration.start_s, calibration.get_end_s())])
    data = observer.generate(execution(schedule))
    assert data.records and all(row['ground_station_id'] != station for row in data.records)
    assert len(data.records) == len([row for row in nominal.records if row['ground_station_id'] != station])
    assert data.provenance['observation_assessment']['usable_exposure_s'] == 30.


def test_partial_station_loss_splits_time_integration_and_preserves_other_scan_data():
    from scenarios.svlbi_cases import scientific_plan
    from scenarios.test_svlbi_sequence import execution
    from mission_planner.plugins.science.svlbi import VisibilityObservationEngine
    schedule = scientific_plan(); scan = schedule.actions[1]
    stations = [row['station_id'] for row in schedule.scenario.config['stations']]
    apply_failures(schedule, [outage(stations, scan.start_s+2., scan.get_end_s()-2.)])
    data = VisibilityObservationEngine().generate(execution(schedule))
    rows = [row for row in data.records if row['scan_id'] == scan.name]
    assert rows and all(row['coherent_integration_s'] == 2. for row in rows)
    assert all(row['end_s'] <= scan.start_s+2. or row['start_s'] >= scan.get_end_s()-2. for row in rows)
    assert data.provenance['observation_assessment']['usable_exposure_s'] == 24.


def test_ground_station_event_reaches_fixed_session_in_its_local_clock():
    from scenarios.test_fixed_svlbi_sessions import inputs
    from scenarios.test_fixed_svlbi_sessions import refined
    from mission_planner.scenarios.spacecraft.spacecraft_sessions import import_fixed_session
    from mission_planner.plugins.science.spacecraft.spacecraft_mission import MissionObservationEngine
    from mission_planner.plugins.scheduler.checker import check_schedule
    mission, source = inputs(science=True)
    _, run = refined(import_fixed_session(mission, source, session_id='session-one', name='imported'))
    scan = next(action for action in run.schedule.actions if action.kind == 'science_scan')
    stations = [row['station_id'] for row in source.scenario.config['stations']]
    apply_failures(run.schedule, [outage(stations, scan.start_s, scan.get_end_s())])
    run.schedule = check_schedule(run.schedule, revalidate_block_configuration=True)
    before = run.to_dict()
    data = MissionObservationEngine().generate(run)
    assert data.arrays['svlbi_sessions']['session-one']['provenance']['observation_assessment']['usable_exposure_s'] == 20.
    assert data.provenance['observation_assessment']['usable_exposure_s'] == 23.
    assert run.to_dict() == before


def test_dual_ground_link_mapping_is_by_channel_id_and_not_ground_link_order():
    plan = schedule()
    plan.scenario.config['resources']['storage']['initial_used_bytes'][0] = 30.
    plan.actions = [Action(name='dual', goal_id='dual', kind='downlink_dual', target_id='', start_s=0., duration_s=6.,
        parameters={'channel_ids': ['b', 'a'], 'channel_rates_bps': [8., 16.], 'data_mode': 'independent',
            'group_fractions': [1., 0., 0., 0., 0., 0., 0.],
            'ground_links': [{'station_id': 'ground-x', 'channel_id': 'a'}, {'station_id': 'ground-y', 'channel_id': 'b'}]})]
    apply_failures(plan, [outage(['ground-x'], 2., 4.)])
    errors, rows, final = spacecraft_resource_trace(plan)
    assert not errors and sum(row['sent_bytes'][0] for row in rows) == 14.
    assert rows[1]['downlink_states'][0]['channels'][0]['station_id'] == 'ground-y'
    assert rows[1]['downlink_states'][0]['channels'][0]['status'] == 'active'
    assert rows[1]['downlink_states'][0]['channels'][1]['status'] == 'unavailable'


@pytest.mark.parametrize('event', [outage(['ground-x'], -1., 2.), outage(['ground-x'], 2., 2.),
    outage(['ground-x'], 2., 7.), outage(['ground-x'], float('nan'), 4.),
    outage(['ground-x', 'ground-x']), outage([]), outage(['ground-x']) | {'load_w': []}])
def test_invalid_station_events_are_rejected_without_changing_plan(event):
    plan = links(); before = plan.to_dict()
    with pytest.raises(PlannerError, match='STATION_FAULT_INVALID'):
        compile_failures(plan.scenario, [event], schedule=plan)
    assert plan.to_dict() == before


def test_selected_twin_and_observer_declare_new_models_before_any_soap_start():
    from mission_planner.app.registry import EngineRegistry
    from mission_planner.plugins.twin.spacecraft.soap_twin import SoapTwin
    from mission_planner.plugins.science.spacecraft.spacecraft import SingleDishObservationEngine
    plan = links()
    plan.scenario.profile.twin, plan.scenario.profile.observation = 'soap', 'single_dish'
    registry = EngineRegistry(plugins=())
    twin = SoapTwin(); registry.register(twin); registry.register(SingleDishObservationEngine())
    events = [fault('downlink_a_failure', at=2.), outage(['ground-y'])]
    compiled = compile_failures(plan.scenario, events, schedule=plan, registry=registry)
    assert {tuple(path) for path, value in compiled} == {('hardware_failures',), ('ground_station_unavailability',)}
    assert twin._simulator is None
    registry.resolve('observation', plan.scenario).spec.capabilities['fault_models'] = []
    with pytest.raises(PlannerError, match='ENGINE_CAPABILITY_MISSING'):
        compile_failures(plan.scenario, events, schedule=plan, registry=registry)
