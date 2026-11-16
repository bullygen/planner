"""The notebook chooses cadence and composition; the library checks explicit dependencies."""

import pytest

from mission_planner.domain import Action, EngineProfile, Goals, ObservationGoal, ScenarioSnapshot, ScheduleCandidate
from mission_planner.errors import PlannerError
from mission_planner.plugins.scheduler.actions import sequence
from mission_planner.plugins.scheduler.spacecraft.observation_sequence import execution_dependencies, sequence_violations


def schedule(rows):
    goals = Goals(name='user-program')
    actions = []
    for name, kind, start, duration, parameters in rows:
        goal = ObservationGoal(name=name, kind=kind, target_id='source', duration_s=duration,
                               resources=['instrument'], parameters=parameters)
        goals.add(goal)
        actions.append(Action(name=name, goal_id=name, kind=kind, target_id='source', start_s=start,
                              duration_s=duration, resources=['instrument'], parameters=parameters))
    scene = ScenarioSnapshot(name='conditions', scenario='spacecraft', epoch_utc='2026-01-01T00:00:00Z',
        horizon_s=1000., time_quantum_s=.1, profile=EngineProfile(name='user-inputs'), sandbox=True)
    return ScheduleCandidate(name='user-schedule', scenario=scene, goals=goals, actions=actions)


def test_two_unequal_scans_need_no_implicit_service_or_calibration():
    plan = schedule([('short', 'science_scan', 0., .25, {}), ('long', 'science_scan', 1., 400., {})])
    assert sequence_violations(plan) == []
    usable, errors = execution_dependencies(plan, plan.actions)
    assert [a.goal_id for a in usable] == ['short', 'long'] and errors == []


def test_user_can_calibrate_two_scans_and_choose_nonadjacent_preparation():
    plan = schedule([
        ('prepare', 'service_scan', 0., .2, {'services_goal_id': 'first'}),
        ('first', 'science_scan', 20., .5, {'service_goal_id': 'prepare', 'calibration_goal_id': 'cal', 'bands': ['x']}),
        ('second', 'science_scan', 21., 5., {'calibration_goal_id': 'cal', 'bands': ['x']}),
        ('cal', 'calibration_scan', 30., .1, {'calibrates_goal_ids': ['first', 'second'], 'bands': ['x']}),
    ])
    assert sequence_violations(plan) == []
    usable, errors = execution_dependencies(plan, plan.actions[:-1])
    assert [a.goal_id for a in usable] == ['prepare']
    assert len(errors) == 2 and all(e.code == 'ACTION_DEPENDENCY_NOT_EXECUTED' for e in errors)


def test_declared_preparation_order_and_changed_links_are_still_checked():
    plan = schedule([('scan', 'science_scan', 0., 1., {'service_goal_id': 'prep'}),
                     ('prep', 'service_scan', 2., .1, {'services_goal_id': 'scan'})])
    assert 'ACTION_DEPENDENCY_ORDER' in {e.code for e in sequence_violations(plan)}
    plan.actions[0].parameters = {'service_goal_id': 'missing'}
    assert {'ACTION_LINK_CHANGED', 'ACTION_DEPENDENCY_MISSING'} <= {e.code for e in sequence_violations(plan)}


def test_future_calibration_is_pending_only_during_prefix_execution():
    plan = schedule([('scan', 'science_scan', 0., 1., {'calibration_goal_id': 'cal'}),
                     ('cal', 'calibration_scan', 2., .1, {'calibrates_goal_ids': ['scan']})])
    plan.actions = plan.actions[:1]
    assert sequence_violations(plan, allow_pending=True) == []
    assert sequence_violations(plan)[0].code == 'ACTION_DEPENDENCY_MISSING'
    assert len(execution_dependencies(plan, plan.actions, allow_pending=True)[0]) == 1
    assert execution_dependencies(plan, plan.actions)[0] == []


def test_sequence_preserves_different_domain_actions_and_only_declared_gap():
    first = ObservationGoal(name='observe', kind='science_scan', target_id='star', resources=['dish'], duration_s=2.)
    second = ObservationGoal(name='transmit', kind='downlink', target_id='receiver', resources=['radio'], duration_s=3.)
    original = [first.to_dict(), second.to_dict()]
    goals, constraints = sequence([first, second], name='user-order', gaps=[{'min_gap_s': 4., 'max_gap_s': 10.}])
    assert [goal.to_dict() for goal in goals.get_items()] == original
    assert constraints[0]['expression'] == {'kind': 'precedence', 'before': 'observe', 'after': 'transmit',
                                           'min_gap_s': 4., 'max_gap_s': 10.}
    goals.get('observe').duration_s = 7.
    assert first.duration_s == 2.
    with pytest.raises(PlannerError, match='ACTION_SEQUENCE_INVALID'):
        sequence([first, second], name='bad', gaps=[{'min_gap_s': 4., 'max_gap_s': 2.}])
