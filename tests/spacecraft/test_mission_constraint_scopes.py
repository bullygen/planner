"""Два окна по 6 s и две цели; модель L3 подменена, годовая программа не считается."""
import pytest

from mission_planner.domain import TimeWindow
from mission_planner.domain.plans import require_checked
from mission_planner.errors import PlannerError
from mission_planner.plugins.outer.spacecraft.mission import allocate_mission
from mission_planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
from mission_planner.plugins.scheduler.mission import refine_next_window
from mission_planner.scenarios.spacecraft.spacecraft import demo_intent
from spacecraft.test_mission_campaigns import TwinFixture
from spacecraft.test_mission_campaigns import window


def program():
    value=demo_intent(exposure_s=3.,scan_count=2)
    value.scenario.horizon_s=12.
    first,second=value.goals.get_items()
    second.windows=[TimeWindow(name='later',start_s=8.,end_s=11.)]
    first.parameters['predicates']={'science':['paired']}
    second.parameters['predicates']={'env':['later']}
    value.scenario.config['constraints']=[
        {'name':'later','kind':'hard','approval_state':'released','expression':{
            'kind':'formula','goal_ids':[second.name],'source':'start >= 8'}},
        {'name':'paired','kind':'soft','approval_state':'released','units':{'suitability':'1'},'expression':{
            'kind':'precedence','before':first.name,'after':second.name,'min_gap_s':1.,'max_gap_s':6.,'unsatisfied_suitability':.25}}]
    return value,[window('first',0.,6.),window('second',6.,12.)]


def test_full_program_constraints_and_group_references_survive_two_prefixes():
    value,windows=program();original=value.to_dict()
    allocation=allocate_mission(value,windows)
    twin=TwinFixture();solver=GdsScheduler(spacecraft_twin=twin)
    first=refine_next_window(allocation,solver,twin)
    assert first.status=='PARTIAL'
    require_checked(first.schedule)
    assert first.schedule.scenario.config['constraints']==[]
    assert first.schedule.goals.get(value.goals.get_items()[0].name).parameters['predicates']=={'science':['paired']}
    saved=first.to_dict()
    second=refine_next_window(allocation,solver,twin,progress=first)
    assert second.status=='REFINED'
    require_checked(second.schedule)
    assert second.schedule.scenario.config['constraints']==value.scenario.config['constraints']
    assert second.schedule.diagnostics['formula_constraints']['snapshot_rule_count']==1
    assert second.schedule.diagnostics['soft_constraints']['rules'][0]['negative_log_suitability']==0.
    assert second.schedule.actions[0].to_dict()==dict(first.schedule.actions[0].to_dict(),locked=True)
    assert value.to_dict()==original and first.to_dict()==saved


def test_typo_in_future_constraint_is_rejected_before_first_window_simulation():
    value,windows=program()
    value.scenario.config['constraints'][0]['expression']['goal_ids']=['unknown']
    allocation=allocate_mission(value,windows)
    twin=TwinFixture()
    with pytest.raises(PlannerError,match='CONSTRAINT_INVALID'):
        refine_next_window(allocation,GdsScheduler(spacecraft_twin=twin),twin)
    assert not twin.calls


def test_deferred_groups_are_visible_and_active_rule_removal_is_rejected():
    from mission_planner.scenarios.spacecraft.spacecraft_observations import observations_report
    from mission_planner.plugins.scheduler.checker import check_schedule
    value,windows=program();allocation=allocate_mission(value,windows)
    twin=TwinFixture();solver=GdsScheduler(spacecraft_twin=twin)
    first=refine_next_window(allocation,solver,twin)
    scope=observations_report(first.schedule)['observations'][0]['predicate_scope']['science']
    assert scope=={'active':[],'deferred':['paired']}
    second=refine_next_window(allocation,solver,twin,progress=first)
    assert observations_report(second.schedule)['observations'][0]['predicate_scope']['science']=={'active':['paired'],'deferred':[]}
    second.schedule.scenario.config['constraints']=[]
    invalid=check_schedule(second.schedule)
    assert invalid.status=='INFEASIBLE'
    assert any(v.code=='OBSERVATION_PREDICATE_CONTEXT_INVALID' for v in invalid.violations)


def test_coarse_local_grid_reserves_slots_but_retains_physical_transition_seconds():
    from mission_planner.domain import Goals, ScheduleCandidate, DynamicConstraintFeedback
    from spacecraft.test_spacecraft_scheduler import intent
    from spacecraft.test_spacecraft_scheduler import ReplayFixture
    value=intent();goals=Goals(name='one');goal=value.goals.get_items()[0].clone()
    goal.windows=[TimeWindow(name='coarse',start_s=60.,end_s=62.)]
    goal.parameters['soap']={'kind':'stop'};goals.add(goal)
    value.goals=goals;value.scenario.horizon_s=120.
    value.scenario.config['transition']['idle_hold_parameters']={'additional_power_w':1.}
    source=ScheduleCandidate(name='coarse',scenario=value.scenario,goals=goals)
    twin=ReplayFixture();solver=GdsScheduler(spacecraft_twin=twin)
    result=solver.repair(source,DynamicConstraintFeedback(name='empty'),window_s=[0.,120.],goal_ids=[goal.name],quantum_s=60.)
    require_checked(result)
    transition=next(a for a in result.actions if a.kind=='slew')
    hold=next(a for a in result.actions if a.kind=='attitude_hold')
    assert transition.duration_s==2. and hold.start_s==2. and hold.get_end_s()==60.
    receipt=next(s for s in result.diagnostics['segments'] if s['kind']=='transition')
    assert receipt['physical_duration_s']==2. and receipt['reserved_duration_s']==60.
    assert receipt['duration_basis']=='confirmed_grid_deadline'
    assert result.diagnostics['gds_grid_cells']==2
    assert [a.to_dict() for a in twin.calls[-1].actions]==[a.to_dict() for a in result.actions]


def test_calendar_assignment_preserves_campaign_labels_and_excludes_fixed_session(monkeypatch):
    from mission_planner.scenarios.spacecraft.spacecraft_campaigns import campaign_windows
    value,_=program();value.scenario.horizon_s=18.
    sessions=[{'session_id':'fixed','mission_year':1,'start_s':6.,'end_s':7.,'locked':True},
              {'session_id':'fixed2','mission_year':1,'start_s':17.,'end_s':18.,'locked':True}]
    value.scenario.config['fixed_svlbi_sessions']=sessions
    windows=campaign_windows([
        {'mission_year':1,'campaign_id':'cold','start_s':0.,'end_s':6.,'allowed_modes':['point']},
        {'mission_year':1,'campaign_id':'later','start_s':6.,'end_s':18.,'allowed_modes':['point']}],
        fixed_sessions=sessions,max_window_s=6.,quantum_s=1.)
    assert [(w['start_s'],w['end_s']) for w in windows]==[(0.,6.),(7.,13.),(13.,17.)]
    def forbidden(*args,**kwargs):
        pytest.fail('Calendar assignment must not construct a GDS time matrix')
    monkeypatch.setattr(GdsScheduler,'compile',forbidden)
    allocation=allocate_mission(value,windows,objective='scientific_value')
    assert allocation.status=='ALLOCATED' and allocation.summary['assignment_pairs']==2
    assert not allocation.summary['physical_validation']
    assert [w['campaign_id'] for w in allocation.windows]==['cold','later','later']
    assert all(w['mission_year']==1 for w in allocation.windows)
    from datetime import datetime
    epoch=datetime.fromisoformat(value.scenario.epoch_utc)
    assert [(datetime.fromisoformat(w['start_utc'])-epoch).total_seconds() for w in allocation.windows]==[0.,7.,13.]
