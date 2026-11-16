"""§§4–5: сохранённые контракты и несколько размещений в сетке 10 s, без SOAP."""
from copy import deepcopy

import pytest

from mission_planner.app.extensions import ApplicationPlugin
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import (Action, BlockPlacement, ConstraintSpec, DynamicConstraintFeedback, EngineProfile,
    ExperimentIntent, Goals, MissionProject, ObservationGoal, PlanEvaluation, PlanNode, ScenarioSnapshot,
    ScheduleCandidate, ScienceEvaluation, SyntheticDataset, TimeWindow, TwinRunResult)
from mission_planner.domain.plans import schedule_hash
from mission_planner.errors import PlannerError
from mission_planner.plugins.scheduler.checker import check_schedule
from mission_planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
from mission_planner.plugins.science.spacecraft.spacecraft_observations import SpacecraftObservations
from mission_planner.plugins.science.spacecraft.spacecraft_observations import observations_report
from mission_planner.plugins.scheduler.spacecraft.spacecraft_predicates import GROUPS
from mission_planner.plugins.scheduler.spacecraft.spacecraft_predicates import validate_predicate_bindings


def intent(count=1):
    scene = ScenarioSnapshot(name='tiny', scenario='spacecraft', epoch_utc='2026-01-01T00:00:00Z',
        horizon_s=10., time_quantum_s=1., profile=EngineProfile(name='unused'),
        config={'sources':[{'source_id':'source','frame':'ICRF','ra_rad':1.,'dec_rad':.2}]})
    goals = Goals(name='goals')
    for index in range(count):
        goals.add(ObservationGoal(name=f'g{index}', kind='point', target_id='source', duration_s=2., resources=['instrument'],
            windows=[TimeWindow(name='window',start_s=0.,end_s=10.)], parameters={'scientific_value':3.,'urgency':.2}))
    return ExperimentIntent(name='intent',scenario=scene,goals=goals)


def schedule(value=None, starts=(0.,)):
    value = value or intent()
    return ScheduleCandidate(name='schedule',scenario=value.scenario.clone(),goals=value.goals.clone(),blocks=value.blocks,
        actions=[Action(name=g.name,goal_id=g.name,kind=g.kind,target_id=g.target_id,resources=g.resources,
                        parameters=g.parameters,start_s=float(start),duration_s=g.duration_s)
                 for g,start in zip(value.goals.get_items(),starts)])


def row(entity, index=0):
    return observations_report(entity)['observations'][index]


def formula(name='allowed', goal_ids=None, source='start >= 4'):
    return {'name':name,'kind':'hard','approval_state':'released','expression':{'kind':'formula','source':source,
            **({'goal_ids':goal_ids} if goal_ids is not None else {})}}


def test_status_requires_current_check_and_reports_l3_separately():
    assert row(intent())['obs_type']['status']=='PENDING'
    original = schedule()
    assert row(original)['obs_type']['status']=='PENDING'
    checked = check_schedule(original)
    assert checked.status=='FEASIBLE'
    assert row(checked)['obs_type']['status']=='FEASIBLE'
    assert row(checked)['checks']=={'l2_checked':True,'l3_validated':False,'locked':False,'repair_applied':False,'stage':'schedule'}
    checked.actions[0].start_s=1.
    assert row(checked)['obs_type']['status']=='PENDING'
    assert observations_report(checked)['check_error']=='PLAN_RECHECK_REQUIRED'
    assert original.status=='DRAFT'


def test_blocked_optional_skipped_and_locked_are_distinct():
    assert row(check_schedule(schedule(starts=())))['obs_type']['status']=='BLOCKED'
    value=intent();value.goals.get('g0').optional=True
    assert row(check_schedule(schedule(value,starts=())))['obs_type']['status']=='SKIPPED'
    locked=schedule();locked.actions[0].locked=True
    result=row(locked)
    assert result['obs_type']['status']=='LOCKED' and not result['checks']['l2_checked']


def test_repair_receipt_is_produced_by_repair_and_invalidated_by_edit(monkeypatch):
    solver=GdsScheduler(physical_checks=False)
    def plan(value,**kwargs):
        return check_schedule(schedule(value))
    monkeypatch.setattr(solver,'plan',plan)
    original=schedule()
    repaired=solver.repair(original,DynamicConstraintFeedback(name='feedback'))
    assert repaired.diagnostics['repair_receipt']['input_schedule_hash']==schedule_hash(original)
    assert row(repaired)['obs_type']['status']=='FEASIBLE_WITH_REPAIR'
    repaired.actions[0].start_s=1.
    checked=check_schedule(repaired)
    assert row(checked)['obs_type']['status']=='FEASIBLE'  # Recheck не выдаёт старый repair за новый.


def test_partial_execution_preserves_completed_goals_without_claiming_overall_success():
    value=intent(2);checked=check_schedule(schedule(value,(0.,4.)))
    twin=TwinRunResult(name='partial',schedule=checked,success=False,
        executed_actions=[checked.actions[0].clone()],feedback=DynamicConstraintFeedback(name='feedback'))
    report=observations_report(twin)
    assert [r['obs_type']['status'] for r in report['observations']]==['COMPLETED','FAILED']
    assert not report['observations'][0]['checks']['l3_validated']
    twin.executed_actions[0].duration_s=1.
    assert row(twin)['obs_type']['status']=='FAILED'
    twin.executed_actions[0].target_id='other'
    with pytest.raises(PlannerError,match='OBSERVATION_CONTEXT_MISMATCH'):
        observations_report(twin)


def test_science_status_requires_matching_dataset_schedule_and_reports_stage():
    from mission_planner.plugins.science.spacecraft.spacecraft import SingleDishScienceEngine
    checked=check_schedule(schedule())
    dataset=SyntheticDataset(name='synthetic',scenario=checked.scenario,schedule_hash=schedule_hash(checked),
        arrays={'goals':[{'goal_id':'g0','priority':1.,'mode':'point','scheduled':True,
                          'optional':False, 'high_priority':False}]},
        records=[{'goal_id':'g0','science_completion':.5,'exposure_s':1.}])
    science=SingleDishScienceEngine().infer(dataset)
    result=PlanEvaluation(name='evaluated',schedule=checked,feasible=True,science=science)
    assert row(result)['obs_type']['status']=='FAILED' and row(result)['checks']['stage']=='science'
    science.provenance['schedule_hash']='stale'
    assert row(result)['obs_type']['status']=='FEASIBLE'


def test_mismatched_twin_is_never_used_as_evidence():
    checked=check_schedule(schedule());foreign=checked.clone();foreign.actions[0].start_s=1.
    twin=TwinRunResult(name='other',schedule=foreign,success=True,feedback=DynamicConstraintFeedback(name='feedback'))
    with pytest.raises(PlannerError,match='OBSERVATION_CONTEXT_MISMATCH'):
        observations_report(PlanEvaluation(name='mixed',schedule=checked,twin=twin,feasible=True))


def test_observation_factory_preserves_full_contract_without_inventing_missing_values():
    from mission_planner.plugins.scheduler.spacecraft.spacecraft_mission import observation_goal
    value=intent();source=value.scenario.config['sources'][0]|{'mode':'point','scientific_value':3.,'urgency':.2,'priority':1.}
    contract={'roll_rad':0.,'pointing_tolerance_rad':1e-4,'partial_science_allowed':False,
        'instrument':{'name':'receiver','provenance':{'synthetic':True},'exclusive_resources':['receiver'],
                      'additional_power_w':0.,'bands':[],'recording_streams':[],'frequency':1.e9},
        'predicates':{'env':['allowed']},'memory':{'storage_policy':'onboard','estimated_bytes':4096},
        'object_history_ref':'source-history','flag_is_slew_needed':True}
    goal=observation_goal(source,duration_s=1200.,windows=[TimeWindow(name='window',start_s=0.,end_s=1200.)],
        contract=contract,orientation={'telescope_axis_body':[1.,0.,0.],'reference_axis_body':[0.,0.,1.]})
    value.goals=Goals(name='single');value.goals.add(goal)
    result=row(value)
    assert result['coords']['ra']==1. and result['coords']['dec']==.2
    assert result['instrument']['frequency']==1.e9 and result['instrument']['filter'] is None
    assert result['memory']==contract['memory'] and result['object']['history_ref']=='source-history'
    assert result['interval']['kwargs']['flag_is_slew_needed'] is True
    assert result['predicates']=={group:['allowed'] if group=='env' else [] for group in GROUPS}
    contract['memory']['estimated_bytes']=0
    assert goal.parameters['memory']['estimated_bytes']==4096


def test_predicate_references_reuse_native_hard_filter_and_soft_cost():
    value=intent();goal=value.goals.get('g0')
    goal.parameters['predicates']={'env':['allowed'],'science':['prefer']}
    value.scenario.config['constraints']=[formula(),{'name':'prefer','kind':'soft','approval_state':'released',
        'expression':{'kind':'suitability','goal_ids':['g0'],'source':'1 / (1 + abs(start - 5))'},'units':{'suitability':'1'}}]
    compiled=GdsScheduler(physical_checks=False).compile(value)[0].compile()
    assert {p.start for p in compiled.domains[0]}=={4,5,6,7,8}
    assert next(p for p in compiled.domains[0] if p.start==5).log_suitability==0.
    assert check_schedule(schedule(value,(0.,))).status=='INFEASIBLE'
    assert check_schedule(schedule(value,(5.,))).status=='FEASIBLE'


@pytest.mark.parametrize('mutation,code',[
    (lambda v:v.goals.get('g0').parameters.update(predicates={'unknown':['allowed']}),'OBSERVATION_PREDICATES_INVALID'),
    (lambda v:v.goals.get('g0').parameters.update(predicates={'env':[{}]}),'OBSERVATION_PREDICATES_INVALID'),
    (lambda v:v.goals.get('g0').parameters.update(predicates={'env':['missing']}),'OBSERVATION_PREDICATE_UNBOUND'),
    (lambda v:v.scenario.config['constraints'][0]['expression'].update(goal_ids=['g1']),'OBSERVATION_PREDICATE_UNBOUND'),
    (lambda v:v.scenario.config['constraints'].append(deepcopy(v.scenario.config['constraints'][0])),'OBSERVATION_PREDICATE_AMBIGUOUS'),
    (lambda v:v.scenario.config['constraints'][0]['expression'].update(kind='unknown'),'OBSERVATION_PREDICATE_UNSUPPORTED')])
def test_invalid_group_or_binding_fails_before_native_allocation_and_in_checker(mutation,code):
    value=intent(2);value.goals.get('g0').parameters['predicates']={'env':['allowed']}
    value.scenario.config['constraints']=[formula()];mutation(value)
    with pytest.raises(PlannerError,match=code):
        GdsScheduler(physical_checks=False).compile(value)
    checked=check_schedule(schedule(value,(0.,4.)))
    assert checked.status=='INFEASIBLE' and any(v.code==code for v in checked.violations)


def test_repeated_block_templates_resolve_predicates_in_local_goal_scope():
    value=intent(2)
    for index in range(2):
        goal=value.goals.get(f'g{index}');goal.parameters['predicates']={'env':['allowed']}
        local=Action(name='a',goal_id='local',kind='point',target_id='source',duration_s=2.,start_s=0.)
        node=PlanNode(name='template',level='block',actions=[local],constraints=[ConstraintSpec(**formula(goal_ids=['local']))])
        value.blocks.append(BlockPlacement(name=f'block{index}',node=node,start_s=float(index*4),
            action_map={'a':f'g{index}'},goal_map={'local':f'g{index}'}))
    validate_predicate_bindings(value.scenario,value.goals.get_items(),value.blocks)
    value.blocks[1].goal_map={'local':'g0'}
    with pytest.raises(PlannerError,match='OBSERVATION_PREDICATE_AMBIGUOUS'):
        validate_predicate_bindings(value.scenario,value.goals.get_items(),value.blocks)


@pytest.mark.parametrize('kwargs',[{'offset':-1},{'limit':101},{'limit':True},{'limit':0},{'offset':1.5}])
def test_page_is_bounded_without_hydrating_big_arrays(kwargs):
    with pytest.raises(PlannerError,match='OBSERVATION_PAGE_INVALID'):
        observations_report(intent(),**kwargs)


def test_view_uses_generic_read_only_task_and_does_not_hydrate_trace():
    plugin=ApplicationPlugin(name='observations',tasks=(SpacecraftObservations,))
    project=MissionProject(name='test');value=intent(2);project.add_item(value)
    planner=MissionPlanner(project,plugins=(plugin,))
    before=project.to_dict()
    result=planner.run_task(value,task='spacecraft_observations',offset='1',limit='1')
    assert result['total']==2 and result['observations'][0]['id']=='g1'
    assert project.to_dict()==before and planner.registry.engines=={}
    assert 'spacecraft_observations' not in planner.describe_operations()
    assert planner.get_catalogue()['tasks']['spacecraft_observations']['read_only']


def test_authenticated_api_runs_read_only_view_for_saved_intent(tmp_path):
    from fastapi.testclient import TestClient
    from mission_planner.adapters.web.api import create_app
    from mission_planner.app.extensions import ExampleTemplate
    plugin=ApplicationPlugin(name='observations',tasks=(SpacecraftObservations,),
        examples={'tiny':ExampleTemplate(title='Контракт',factory=lambda **kwargs:intent(),instruction='Проверьте контракт',default=True)})
    app=create_app(tmp_path,plugins=(plugin,),allow_insecure_lan=True,allowed_hosts=['testserver'])
    app.state.auth.create_user('operator','test-password-with-length','admin',bootstrap=True)
    with TestClient(app) as client:
        url='/api/projects/tiny/objects/intent/tasks/spacecraft_observations'
        assert client.get(url).status_code==401
        response=client.post('/api/session/login',json={'username':'operator','password':'test-password-with-length'})
        client.headers['x-csrf-token']=response.json()['csrf_token']
        assert client.post('/api/projects',json={'id':'tiny'}).status_code==200
        fingerprint=client.get('/api/projects/tiny').json()['fingerprint']
        created=client.post('/api/projects/tiny/demo',json={'fingerprint':fingerprint})
        assert created.status_code==200,created.text
        response=client.get(url+'?offset=0&limit=1')
        assert response.status_code==200,response.text
        assert response.json()['observations'][0]['obs_type']['status']=='PENDING'
        assert client.get(url+'?limit=101').json()['code']=='OBSERVATION_PAGE_INVALID'
        assert client.get(url+'?unknown=1').json()['code']=='OBSERVATION_PAGE_INVALID'


@pytest.mark.parametrize('mutation',[
    lambda twin:twin.executed_actions.append(twin.executed_actions[0].clone()),
    lambda twin:setattr(twin.executed_actions[0],'start_s',1.),
    lambda twin:setattr(twin.executed_actions[0],'duration_s',3.),
    lambda twin:setattr(twin.executed_actions[0],'goal_id','absent')])
def test_execution_mask_cannot_invent_placements_or_duplicate_goals(mutation):
    checked=check_schedule(schedule())
    twin=TwinRunResult(name='execution',schedule=checked,success=True,
        executed_actions=[checked.actions[0].clone()],feedback=DynamicConstraintFeedback(name='feedback'))
    mutation(twin)
    with pytest.raises(PlannerError,match='OBSERVATION_CONTEXT_MISMATCH'):
        observations_report(twin)


def test_calibration_coordinates_are_read_from_their_catalogue_and_conflicts_rejected():
    from mission_planner.plugins.science.data_products import calibration_catalogue
    value=intent();goal=value.goals.get('g0');goal.kind='calibration';goal.target_id='cal'
    source={'source_id':'cal','frame':'ICRF','ra_rad':2.,'dec_rad':.1,'priority':1.,'roles':['flux'],
        'measurements':{'band':{'epoch_utc':value.scenario.epoch_utc,'evidence_ref':'synthetic-fixture',
            'flux_jy':1.,'compact_fraction':.9,'fractional_variability':.01}}}
    value.scenario.config['calibration']={'catalogue':calibration_catalogue(name='cal',sources=[source]).to_dict()}
    result=row(value)
    assert result['coords']['ra']==2. and result['coords']['dec']==.1 and result['coords']['frame']=='ICRF'
    value.scenario.config['sources'].append(source|{'ra_rad':3.})
    with pytest.raises(PlannerError,match='OBSERVATION_CONTEXT_MISMATCH'):
        observations_report(value)
