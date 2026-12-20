"""Explicit windows do not infer an experiment program or fixed mission duration."""

from planner.domain import EngineProfile, ExperimentIntent, Goals, ObservationGoal, ModelSnapshot, TimeWindow
from planner.errors import PlannerError
from planner.plugins.outer.windows import allocate_windows
import pytest


def test_arbitrary_domain_and_duration_keep_user_window_assignments():
    goals = Goals(name='commands')
    for name, kind, start in [('read-a', 'read_sensor', 0.), ('heat-b', 'heat_sample', 2.)]:
        goals.add(ObservationGoal(name=name, kind=kind, target_id='sample', duration_s=.5,
            resources=['laboratory'], windows=[TimeWindow(name='allowed', start_s=start, end_s=start+2.)],
            parameters={'batch_anchor_goal_id': 'read-a'}))
    intent = ExperimentIntent(name='laboratory', goals=goals, snapshot=ModelSnapshot(
        name='world', domain='user-laboratory', horizon_s=4., time_quantum_s=.5,
        epoch_utc='2026-10-09T00:00:00Z', profile=EngineProfile(name='user-models'), sandbox=False))
    before = intent.to_dict()
    windows = [{'window_id': key, 'start_s': start, 'end_s': start+2.,
                'quantum_s': .5, 'goal_ids': [goal]}
               for key, start, goal in [('first', 0., 'read-a'), ('second', 2., 'heat-b')]]
    windows[0]['end_s'] = 1.5
    allocation = allocate_windows(intent, list(reversed(windows)))
    assert [w["window_id"] for w in allocation.windows] == ['first', 'second']
    assert {w['window_id']: w['goal_ids'] for w in allocation.windows} == {'first': ['read-a'], 'second': ['heat-b']}
    assert allocation.summary['full_horizon_s'] == 4.
    assert intent.to_dict() == before
    windows[0]['goal_ids'] = ['unknown']
    with pytest.raises(PlannerError, match='1635_WINDOW_ALLOCATION_INVALID'):
        allocate_windows(intent, windows)


@pytest.mark.parametrize('station_count', [1, 2, 3])
def test_window_engine_executes_an_antenna_program_through_public_api(station_count):
    from tests.fixtures.antenna import demo_intent
    from planner import MissionPlanner
    from planner.domain import MissionProject

    intent = demo_intent(scan_count=2)
    intent.snapshot.config['stations'] = intent.snapshot.config['stations'][:station_count]
    intent.snapshot.config['minimum_stations_per_science_scan'] = station_count
    for goal in intent.goals.get_items():
        goal.resources = goal.resources[:station_count]
    intent.snapshot.profile.scheduler = 'windowed_gds'
    intent.snapshot.config['gds'].update(iterations=20, restarts=1, repair_steps=10)
    intent.snapshot.config['session_windows'] = [
        {'window_id': 'first', 'start_s': 0., 'end_s': 150., 'quantum_s': 5., 'goal_ids': ['scan-0']},
        {'window_id': 'second', 'start_s': 150., 'end_s': 300., 'quantum_s': 5., 'goal_ids': ['scan-1']},
    ]
    project = MissionProject(name='antenna-windows')
    project.add_item(intent)
    planner = MissionPlanner(project)
    plan = planner.schedule(intent)
    assert plan.status == 'FEASIBLE'
    assert plan.diagnostics['session_windows']['status'] == 'REFINED'
    execution = planner.simulate(plan)
    assert execution.success and {a.goal_id for a in execution.executed_actions} == {'scan-0', 'scan-1'}


def test_empty_station_window_never_uses_the_spacecraft_default():
    from planner.plugins.scheduler.windows import WindowScheduler
    from tests.fixtures.antenna import demo_intent

    intent = demo_intent(scan_count=1)
    intent.goals = Goals(name='idle')
    intent.snapshot.config['session_windows'] = [
        dict(window_id='idle', start_s=0., end_s=intent.snapshot.horizon_s, quantum_s=5., goal_ids=[])]
    from planner.plugins.twin.antenna.antennaarray import AntennaTwin
    plan = WindowScheduler(twin=AntennaTwin()).plan(intent)
    assert plan.status == 'FEASIBLE' and plan.diagnostics['dynamic_twin']['name'] == 'antenna'
    assert not plan.actions and 'session_hierarchy' not in plan.diagnostics
