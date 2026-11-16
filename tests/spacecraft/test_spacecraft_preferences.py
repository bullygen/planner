"""§22: буквальная телеметрия и искусственный oracle; без native SOAP и миссий."""

from copy import deepcopy
from types import SimpleNamespace as NS
import math

import gds
import pytest

from mission_planner.domain import Action, ObservationGoal
from mission_planner.errors import PlannerError
from mission_planner.plugins.scheduler.spacecraft.preference_contract import validate
from mission_planner.plugins.scheduler.spacecraft.spacecraft_preference_metrics import summarize
from mission_planner.plugins.scheduler.spacecraft.spacecraft_preference_metrics import momentum_growth
from mission_planner.plugins.scheduler.spacecraft.spacecraft_preferences import SpacecraftPreferenceProvider
from optimization.test_gds_network_weights import problem


def goal(name='a', kind='point', priority=1., mode='A'):
    return ObservationGoal(name=name, kind=kind, target_id='fixture', duration_s=2., resources=['spacecraft'],
                           priority=priority, parameters={'produces_observations': True, 'mode': mode})


def action(g, start):
    return Action(name=g.name, goal_id=g.name, kind=g.kind, target_id=g.target_id, start_s=start,
                  duration_s=g.duration_s, resources=g.resources, parameters=deepcopy(g.parameters))


def configuration(rules=('total_slew_time_s',)):
    units = {'minimum_battery_reserve_margin_ah': 'A h', 'minimum_memory_free_bytes': 'byte',
             'wheel_momentum_growth_nms': 'N m s'}
    return {'max_evaluations': 50, 'cache_entries': 4,
            'rules': [{'metric': metric, 'weight': 1., 'scale': {'value': 1., 'unit': units.get(metric, 's' if metric.endswith('_s') else '1')}}
                      for metric in rules]}


def fixture():
    goals = [goal('a', priority=2.), goal('b', priority=3., mode='B'), goal('c', priority=5.), goal('d', 'scan_bkna')]
    config = {'scheduling_preferences': configuration([
        'total_slew_time_s', 'dump_count', 'minimum_battery_reserve_margin_ah', 'minimum_memory_free_bytes',
        'program_fragmentation', 'class_completion_deficit:point', 'missed_observation_priority',
        'minimum_locked_slack_s', 'instrument_mode_switches', 'downlink_busy_time_s'])}
    raw = config['scheduling_preferences']
    raw.update(class_targets={'point': .9}, programs={'long': {'goal_ids': ['a','b'], 'maximum_gap_s': 3.}}, mode_paths=[['mode']])
    actions = [action(goals[0], 0.), action(goals[1], 10.)]
    slew = Action(name='slew', goal_id='slew', kind='slew', target_id='fixture', start_s=2., duration_s=2., resources=['spacecraft'],
                  parameters={'generated_transition': True, 'transition_to': 'b', 'soap': {'kind': 'slew'}})
    downlinks = [Action(name=f'link-{i}', goal_id=f'link-{i}', kind=f'downlink_{i}', target_id='fixture', start_s=1., duration_s=10., resources=['bus']) for i in (1,2)]
    hold = Action(name='hold', goal_id='hold', kind='idle', target_id='fixture', start_s=4., duration_s=6., resources=['spacecraft'], parameters={'generated_idle_hold': True})
    scene = NS(scenario='spacecraft', config=config, horizon_s=12.)
    execution = NS(success=True, schedule=NS(scenario=scene, actions=[*actions,slew,*downlinks,hold]),
        metrics={'total_slew_time_s': 2., 'dump_count': 0, 'minimum_battery_reserve_margin_ah': 7., 'minimum_memory_free_bytes': 100.},
        metric_units={'total_slew_time_s': 's', 'dump_count': '1', 'minimum_battery_reserve_margin_ah': 'A h', 'minimum_memory_free_bytes': 'byte'})
    return goals, execution, validate(scene, goals)


def test_all_schedule_preferences_have_measured_meaning_and_explicit_quota():
    goals, execution, policy = fixture()
    report = summarize(execution, goals, policy, locked_actions=[{'goal_id':'b','start_s':10.}])
    v=report['metrics']
    assert v['total_slew_time_s']==2. and v['dump_count']==0
    assert v['minimum_battery_reserve_margin_ah']==7. and v['minimum_memory_free_bytes']==100.
    assert v['downlink_busy_time_s']==4.  # [1,4] и [10,11]; duplicate link не удваивает время.
    assert v['program_fragmentation']==1 and v['instrument_mode_switches']==1
    assert v['class_completion_deficit:point']==pytest.approx(.9-2/3)
    assert v['missed_observation_priority']==6.
    assert v['minimum_locked_slack_s']==6.  # 10 - предшествующий end=2 - slew=2.


def test_failed_execution_has_no_zero_resource_cost_or_fake_margin():
    goals, execution, policy=fixture(); execution.success=False
    assert all(value is None for value in summarize(execution, goals, policy)['metrics'].values())


def test_no_locked_session_is_inapplicable_and_missing_future_session_unknown():
    goals, execution, policy=fixture()
    assert summarize(execution,goals,policy)['metrics']['minimum_locked_slack_s'] is None
    assert summarize(execution,goals,policy,locked_actions=[{'goal_id':'c','start_s':15.}])['metrics']['minimum_locked_slack_s'] is None


def test_resource_metric_unit_conversion_is_explicit():
    goals, execution, policy=fixture()
    execution.metrics['minimum_battery_reserve_margin_ah']=3600.
    execution.metric_units['minimum_battery_reserve_margin_ah']='C'
    assert summarize(execution,goals,policy)['metrics']['minimum_battery_reserve_margin_ah']==1.
    execution.metric_units['minimum_memory_free_bytes']='s'
    with pytest.raises(PlannerError, match='UNIT_INCOMPATIBLE'):
        summarize(execution,goals,policy)


def wheel_execution():
    config={'wheel_momentum_limits_nms':[20.,20.], 'soap_payload':{'simulation':{'output_step':1.},
        'control_systems':{'reaction_wheels':{'parameters':[{'inertia':[1.,1.,1.], 'initial_speed':[-2.,0.]}]}}}}
    return NS(schedule=NS(scenario=NS(config=config,horizon_s=3.)), telemetry_units={'rw_1':'N m s','rw_2':'N m s'},
        telemetry=[{'table':'telemetry','time_s':t,'rw_1':h1,'rw_2':h2} for t,h1,h2 in [(0,-2,0),(1,-5,1),(2,1,1),(3,4,2)]])


def test_momentum_growth_is_positive_variation_of_modulus_not_net_change():
    assert momentum_growth(wheel_execution())==8.  # Первый маховик 3+0+3, второй 1+0+1.


@pytest.mark.parametrize('damage', ['gap','missing','unordered','short','nan'])
def test_incomplete_momentum_trace_never_becomes_zero_growth(damage):
    value=wheel_execution()
    if damage=='gap': value.telemetry.pop(1)
    if damage=='missing': value.telemetry[1].pop('rw_2')
    if damage=='unordered': value.telemetry[1]['time_s']=0.
    if damage=='short': value.telemetry.pop()
    if damage=='nan':
        value.telemetry[1]['rw_1']=math.nan
        with pytest.raises(PlannerError,match='METRIC_VALUE_INVALID'): momentum_growth(value)
        return
    assert momentum_growth(value) is None


@pytest.mark.parametrize('change', [
    lambda c:c.update(max_evaluations=True), lambda c:c.update(cache_entries=0),
    lambda c:c['rules'][0].update(weight=-1), lambda c:c['rules'][0].update(metric='invented'),
    lambda c:c['rules'][0].update(scale={'value':0.,'unit':'s'}),
    lambda c:c.update(class_targets={'unknown':.5}), lambda c:c.update(class_targets={'point':1.1}),
    lambda c:c.update(unrecognized=True), lambda c:c.update(programs={'x':{'goal_ids':['absent'],'maximum_gap_s':0.}}),
])
def test_policy_errors_precede_any_native_or_physical_call(change):
    raw=configuration(); change(raw)
    with pytest.raises(PlannerError): validate(NS(scenario='spacecraft',config={'scheduling_preferences':raw}),[goal()])


class CallbackFixture:
    """Литеральный causal oracle: поздний слот дороже; не модель космического аппарата."""
    def __init__(self, count=1):
        self.goals=[NS(duration_s=1.,resources=['spacecraft'],parameters={'soap':{'kind':'none'}}) for _ in range(count)]
        self.origin_s=0.;self.forecast_end_s=2.;self.parallel=False
        self.scenario=NS(config={})
        self.preference_policy={**configuration(), 'rules':[{'metric':'total_slew_time_s','weight':2.,'scale':1.,'unit':'s','direction':'minimize'}]}
        self.calls=[]
    def replay(self,records,horizon,context):
        self.calls.append((records,horizon,context))
        cost=sum((index+1)*start for index,start,duration in records)
        return {'success':True,'preference_metrics':{'metrics':{'total_slew_time_s':cost},'metric_units':{'total_slew_time_s':'s'}}}


def test_conditional_cost_updates_from_whole_assignment_and_scalar_cache_is_bounded():
    native=problem(2).compile(); callbacks=CallbackFixture(2)
    provider=SpacecraftPreferenceProvider(callbacks,quantum_s=1.)
    provider.policy['cache_entries']=2
    result=provider(native,[[1,0],[0,1]])
    assert result.biases==[0.,-2.,0.,-4.]
    assert len(provider.cache)==2 and len(callbacks.calls)==4
    assert any(records==[(0,0.,1.),(1,1.,1.)] for records,_,_ in callbacks.calls)
    result=provider(native,[[0,1],[1,0]])
    assert result.biases==[0.,-2.,0.,-4.] and provider.evaluations>3
    assert all(value is None or set(value)=={'metrics','metric_units'} for value in provider.cache.values())


def test_ambiguous_other_row_does_not_invent_a_physical_schedule():
    callbacks=CallbackFixture(2); provider=SpacecraftPreferenceProvider(callbacks,quantum_s=1.)
    result=provider(problem(2).compile(),[[1,1],[1,1]])
    assert result.biases==[0.,0.,0.,0.] and not callbacks.calls
    assert provider.report()['ambiguous_rows_skipped']==2


def test_parallel_context_changes_when_other_resource_placement_changes():
    native=problem(2).compile();callbacks=CallbackFixture(2)
    callbacks.parallel=True;callbacks.goals[1].resources=['bus']
    provider=SpacecraftPreferenceProvider(callbacks,quantum_s=1.)
    provider.evaluate(native,[0,1]);provider.evaluate(native,[0,0])
    assert callbacks.calls[0][0]==callbacks.calls[1][0]==[(0,0.,1.)]
    assert callbacks.calls[0][1]==callbacks.calls[1][1]==2.
    assert callbacks.calls[0][2]!=callbacks.calls[1][2]
    assert provider.evaluations==2


def test_explicit_evaluation_budget_is_enforced_without_success_fallback():
    callbacks=CallbackFixture(); callbacks.preference_policy['max_evaluations']=1
    with pytest.raises(PlannerError,match='COMPUTE_BUDGET'):
        SpacecraftPreferenceProvider(callbacks,quantum_s=1.)(problem().compile(),[[0,0]])


def test_complete_plan_missing_selected_physics_metric_is_rejected():
    provider=SpacecraftPreferenceProvider(CallbackFixture(),quantum_s=1.)
    with pytest.raises(PlannerError,match='SOFT_METRIC_UNAVAILABLE'):
        provider.cost({'metrics':{}},complete=True)
    assert provider.cost({'metrics':{}},complete=False) is None


def test_locked_sessions_only_in_the_immutable_past_do_not_require_future_slack():
    callbacks=CallbackFixture();callbacks.origin_s=1.
    callbacks.scenario.config={'locked_actions':[{'goal_id':'past','start_s':0.}]}
    callbacks.preference_policy['rules']=[{'metric':'minimum_locked_slack_s','unit':'s',
                                         'weight':1.,'scale':1.,'direction':'maximize'}]
    assert SpacecraftPreferenceProvider(callbacks,quantum_s=1.).cost({'metrics':{'minimum_locked_slack_s':None}},complete=True)==0.


def test_native_provider_can_evaluate_conditionals_without_recursion_and_accept_seed():
    value=problem();callbacks=CallbackFixture();provider=SpacecraftPreferenceProvider(callbacks,quantum_s=1.)
    value.set_network_weight_provider(provider,'literal-v1')
    options=gds.SolverOptions();options.iterations=4;options.restarts=1;options.repair_steps=1
    result=gds.solve_gds(value.compile(),options,[1])
    assert result.feasible and result.assignment==[0]
    assert callbacks.calls and result.search_statistics['network_weight_updates']>=2


def test_gds_scheduler_connects_physical_preferences_and_seeds_existing_plan():
    """Весь публичный plan/repair на одном действии с буквальной подстановкой L3."""
    from mission_planner.domain import Goals, ScheduleCandidate, TimeWindow, DynamicConstraintFeedback
    from mission_planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
    from spacecraft.test_spacecraft_scheduler import intent
    from spacecraft.test_spacecraft_scheduler import ReplayFixture
    class LiteralMetrics(ReplayFixture):
        def simulate_nominal(self, schedule, seed):
            result=super().simulate_nominal(schedule,seed)
            # Искусственная стоимость start_s служит известным oracle теста.
            # Это не оценка времени реального перенаведения или ресурса аппарата.
            result.metrics={'total_slew_time_s':sum(a.start_s for a in schedule.actions if a.parameters.get('produces_observations'))}
            result.metric_units={'total_slew_time_s':'s'}
            return result
    source=intent(); source.scenario.horizon_s=2.
    source.scenario.config['scheduling_preferences']=configuration()
    source.scenario.config['scheduling_preferences']['rules'][0]['weight']=2.
    chosen=source.goals.get_items()[0].clone()
    chosen.duration_s=1.;chosen.windows=[TimeWindow(name='two-slots',start_s=0.,end_s=2.)]
    chosen.parameters['target_quaternion_wxyz']=[1.,0.,0.,0.]
    source.goals=Goals(name='one');source.goals.add(chosen)
    source.initial_schedule=ScheduleCandidate(name='initial',scenario=source.scenario.clone(),goals=source.goals.clone(),actions=[action(chosen,1.)])
    oracle=LiteralMetrics(); scheduler=GdsScheduler(spacecraft_twin=oracle)
    result=scheduler.plan(source)
    assert result.status=='FEASIBLE'
    assert next(a for a in result.actions if a.goal_id==chosen.name).start_s==0.
    assert result.diagnostics['gds_counters']['network_weight_provider_calls']>0
    assert result.diagnostics['gds_counters']['min_conflicts_calls']==0
    assert result.diagnostics['network_preferences']['final_conditional_metrics']['metrics']['total_slew_time_s']==0.
    repaired=scheduler.repair(result,DynamicConstraintFeedback(name='repair-fixture'))
    assert repaired.status=='FEASIBLE' and repaired.diagnostics['gds_counters']['network_weight_provider_calls']>0


def test_gui_help_exposes_policy_fields_with_scenario_and_level():
    from mission_planner.domain.configuration_help import configuration_help
    # Глава описывает также наблюдения, приборы и L4; проверяем именно поля политики L2.
    rows=[r for r in configuration_help()['entries'] if r['path'][:2]==['config','scheduling_preferences']]
    assert all(r['guide']=='L2_scheduler/spacecraft/observations.md' for r in rows)
    assert rows and all(r['scenarios']==['spacecraft','svlbi'] and r['layer']=='L2' for r in rows)
    assert {'rules','max_evaluations','cache_entries','class_targets','programs','mode_paths'} <= {
        r['path'][-1] for r in rows if len(r['path'])==3}


def test_window_repair_physically_replays_preserved_future_in_full_forecast():
    from mission_planner.domain import ScheduleCandidate, TimeWindow, DynamicConstraintFeedback
    from mission_planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
    from spacecraft.test_spacecraft_scheduler import intent
    from spacecraft.test_spacecraft_scheduler import ReplayFixture
    class LiteralMetrics(ReplayFixture):
        def simulate_nominal(self,schedule,seed):
            result=super().simulate_nominal(schedule,seed)
            result.metrics={'total_slew_time_s':sum(a.start_s for a in schedule.actions if a.parameters.get('produces_observations'))}
            result.metric_units={'total_slew_time_s':'s'}
            return result
    source=intent();source.scenario.horizon_s=4.
    source.scenario.config['scheduling_preferences']=configuration()
    source.scenario.config['scheduling_preferences']['rules'][0]['weight']=2.
    first,second=source.goals.get_items()
    for g in (first,second):
        g.duration_s=1.;g.parameters['target_quaternion_wxyz']=[1.,0.,0.,0.]
    first.windows=[TimeWindow(name='first',start_s=0.,end_s=2.)]
    second.windows=[TimeWindow(name='second',start_s=3.,end_s=4.)]
    future=action(second,3.);future.locked=True
    plan=ScheduleCandidate(name='before',scenario=source.scenario,goals=source.goals,
                           actions=[action(first,1.),future])
    oracle=LiteralMetrics()
    result=GdsScheduler(spacecraft_twin=oracle).repair(plan,DynamicConstraintFeedback(name='none'),
        window_s=[0.,2.],goal_ids=[first.name])
    assert result.status=='FEASIBLE',result.to_dict()
    assert next(a for a in result.actions if a.goal_id==first.name).start_s==0.
    assert next(a for a in result.actions if a.goal_id==second.name).to_dict()==future.to_dict()
    report=result.diagnostics['network_preferences']
    assert report['forecast_end_s']==4. and report['preserved_future_actions']==1
    assert report['final_conditional_metrics']['metrics']['total_slew_time_s']==3.
    assert any(s.scenario.horizon_s==4. and {a.goal_id for a in s.actions}>={first.name,second.name} for s in oracle.calls)
