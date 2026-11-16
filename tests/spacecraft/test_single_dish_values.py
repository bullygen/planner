"""Четыре синтетические маски экспозиции; без вызовов физического симулятора."""
import pytest

from mission_planner.domain import (Action, DynamicConstraintFeedback, EngineProfile, Goals, ObservationGoal,
    PlanEvaluation, ScenarioSnapshot, ScheduleCandidate, TwinRunResult)
from mission_planner.errors import PlannerError
from mission_planner.plugins.science.spacecraft.spacecraft import SingleDishObservationEngine
from mission_planner.plugins.science.spacecraft.spacecraft import SingleDishScienceEngine
from mission_planner.plugins.science.spacecraft.spacecraft_observations import observations_report


def execution():
    scene=ScenarioSnapshot(name='values',scenario='spacecraft',horizon_s=16.,time_quantum_s=1.,
        epoch_utc='2026-01-01T00:00:00Z',profile=EngineProfile(name='unused'),config={})
    goals=Goals(name='goals');actions=[]
    for index,(value,priority,urgency,partial) in enumerate([(100.,.1,2.,False),(10.,2.,3.,True),(1000.,3.,50.,False),(10.,.05,4.,False)]):
        goal=ObservationGoal(name=f'g{index}',target_id='source',kind='point',duration_s=4.,priority=priority,optional=index==3,
            parameters={'scientific_value':value,'urgency':urgency,'produces_observations':True,
                        'partial_science_allowed':partial,'low_priority_too':index==3})
        goals.add(goal)
        if index<3:
            actions.append(Action(name=goal.name,goal_id=goal.name,kind=goal.kind,target_id=goal.target_id,
                start_s=float(index*4),duration_s=4.,parameters=goal.parameters))
    schedule=ScheduleCandidate(name='plan',scenario=scene,goals=goals,actions=actions)
    actual=[a.clone() for a in actions];actual[1].duration_s=actual[2].duration_s=2.
    return TwinRunResult(name='partial',schedule=schedule,success=False,executed_actions=actual,
        feedback=DynamicConstraintFeedback(name='feedback'))


def test_partial_contract_keeps_scientific_priority_urgency_and_per_goal_completion_separate():
    twin=execution();original=twin.to_dict()
    data=SingleDishObservationEngine().generate(twin)
    result=SingleDishScienceEngine().infer(data);m=result.metrics
    assert m['observation_completion']=={'g0':1.,'g1':.5,'g2':0.,'g3':0.}
    assert m['scientific_value']==105. and m['requested_scientific_value']==1120.
    assert m['completed_priority']==1.1 and m['requested_priority']==5.15
    assert m['completed_urgency']==3.5 and m['requested_urgency']==59.
    assert m['science_completion']==pytest.approx(1.1/5.15)
    assert m['mandatory_completion_fraction']==.5 and m['too_skipped_count']==1
    assert m['missed_mandatory_goals']==2
    assert all(result.metric_units['completion_by_class:'+key]=='1' for key in m['completion_by_class'])
    assert {key:m['completion_by_class:'+key] for key in m['completion_by_class']}==m['completion_by_class']
    assert m['predicted_snr'] is None and m['fisher_information'] is None and result.fidelity=='proxy'
    evaluated=PlanEvaluation(name='evaluated',schedule=twin.schedule,twin=twin,science=result,feasible=False)
    rows=observations_report(evaluated)['observations']
    assert rows[1]['value']['completion_fraction']==.5 and rows[2]['value']['completion_fraction']==0.
    assert twin.to_dict()==original


def test_unknown_science_components_are_not_replaced_by_arbitrary_weights():
    twin=execution();goal=twin.schedule.goals.get('g3')
    del goal.parameters['scientific_value'];del goal.parameters['urgency']
    result=SingleDishScienceEngine().infer(SingleDishObservationEngine().generate(twin))
    assert result.metrics['scientific_value'] is None and result.metrics['requested_scientific_value'] is None
    assert result.metrics['completed_urgency'] is None and result.metrics['requested_urgency'] is None
    assert result.metrics['completed_priority']==1.1


def test_survey_completion_counts_whole_points_separately_from_partial_exposure():
    from mission_planner.operations.workflow import objective_values
    twin=execution()
    data=SingleDishObservationEngine().generate(twin)
    for goal in data.arrays['goals'][:3]:
        goal['survey_id']='survey';goal['mode']='spectral_survey'
    result=SingleDishScienceEngine().infer(data)
    assert result.metrics['completion_by_survey']['survey']=={
        'completed_points':1,'requested_points':3,'completion_fraction':1/3}
    assert result.metrics['completion_by_survey:survey']==1/3
    assert result.metric_units['completion_by_survey:survey']=='1'
    twin.schedule.scenario.config['objectives']=[dict(name='survey',source='science',
        metric='completion_by_survey:survey',direction='max',unit='%')]
    assert objective_values(twin.schedule,result,twin)=={'survey':pytest.approx(100/3)}


@pytest.mark.parametrize('key,value',[('scientific_value',-1.),('urgency',float('nan')),('priority',True)])
def test_invalid_components_are_rejected(key,value):
    data=SingleDishObservationEngine().generate(execution());data.arrays['goals'][0][key]=value
    with pytest.raises(PlannerError,match='SCIENCE_VALUE_INVALID'):
        SingleDishScienceEngine().infer(data)


@pytest.mark.parametrize('mutation',[
    lambda data:data.records.append(data.records[0].copy()),
    lambda data:data.records[0].update(science_completion=1.5),
    lambda data:data.records[0].update(science_completion=float('nan')),
    lambda data:data.records[0].update(goal_id='unknown')])
def test_invalid_completion_records_cannot_change_science_scores(mutation):
    data=SingleDishObservationEngine().generate(execution());mutation(data)
    with pytest.raises(PlannerError,match='SCIENCE_DATA_INVALID'):
        SingleDishScienceEngine().infer(data)
