"""A31: точный счёт подключённых станций; без GDS, каталогов, шума и нагрузок."""

from copy import deepcopy
from types import SimpleNamespace

import pytest

from mission_planner.errors import PlannerError
from mission_planner.physics.antenna.antenna_network import network_availability
from mission_planner.physics.antenna.antenna_network import summarize_network_samples


def scene(count=3, **config):
    return SimpleNamespace(scenario='antennaarray', horizon_s=10., config={
        'stations': [{'station_id': str(i)} for i in range(count)],
        'minimum_stations_per_science_scan': 3, **config})


@pytest.mark.parametrize('count,reserve,zero,bottleneck', [(0,-3,False,True),(2,-1,False,True),(3,0,True,True),(4,1,False,False),(5,2,False,False)])
def test_exact_count_necessary_condition_not_a_probability(count,reserve,zero,bottleneck):
    report=network_availability(scene(count))
    assert report['structural_redundancy']==reserve
    assert report['structural_zero_redundancy']==zero and report['structural_bottleneck']==bottleneck
    assert report['n_minus_one_count_condition']==(reserve>0)
    assert report['minimum_available_stations']==count
    assert 'success_probability' not in report


def test_overlapping_drive_and_observation_outages_count_station_once():
    value=scene(4)
    value.config['stations'][0].update(unavailable=[[-4.,2.],[3.,5.]], observation_unavailable=[[1.,4.],[5.,7.],[12.,13.]])
    value.config['stations'][1]['observation_unavailable']=[[6.,8.]]
    before=deepcopy(value.config)
    report=network_availability(value)
    assert report['intervals']==[
        {'start_s':0.,'end_s':6.,'n_available':3,'structural_redundancy':0},
        {'start_s':6.,'end_s':7.,'n_available':2,'structural_redundancy':-1},
        {'start_s':7.,'end_s':8.,'n_available':3,'structural_redundancy':0},
        {'start_s':8.,'end_s':10.,'n_available':4,'structural_redundancy':1}]
    assert report['bottleneck_duration_s']==8. and report['insufficient_stations_duration_s']==1.
    assert value.config==before
    after=network_availability(value,begin_s=7.,include_intervals=False)
    assert after['interval_s']==[7.,10.] and after['structural_redundancy']==0
    assert after['insufficient_stations_duration_s']==0. and 'intervals' not in after


def test_static_flags_explicit_minimum_and_horizon_without_sampling():
    value=scene(5,minimum_stations_per_science_scan=2)
    value.config['stations'][0]['available']=False
    value.config['stations'][1]['enabled']=False
    value.config['stations'][1]['observation_unavailable']=[[1.,9.]]
    value.horizon_s=1e12  # Один аналитический интервал: никакого многолетнего rollout.
    result=network_availability(value)
    assert result['minimum_stations_per_science_scan']==2 and result['structural_redundancy']==1
    assert len(result['intervals'])==1 and result['intervals'][0]['end_s']==1e12


@pytest.mark.parametrize('patch',[
    {'station_id':'0'}, {'available':'false'}, {'enabled':0}, {'unavailable':[[2.,1.]]},
    {'unavailable':[[1.,float('nan')]]}, {'observation_unavailable':[True]}, {'unavailable':{}}])
def test_invalid_station_contract_is_not_assumed_available(patch):
    value=scene(); value.config['stations'][1].update(patch)
    with pytest.raises(PlannerError,match='NETWORK_AVAILABILITY_INVALID'):network_availability(value)


@pytest.mark.parametrize('config',[{'minimum_stations_per_science_scan':0},{'minimum_stations_per_science_scan':True},
    {'legacy_two_station_mode':'false'}])
def test_minimum_and_mode_are_explicit(config):
    with pytest.raises(PlannerError):network_availability(scene(**config))


def test_unknown_sample_is_not_zero_reserve_or_a_known_verdict():
    known={'network_availability':network_availability(scene(4),include_intervals=False)}
    result=summarize_network_samples([known,{}])
    assert result['sample_minimum_redundancy_range']==[1,1]
    assert result['unknown_samples']==1 and result['structural_bottleneck'] is None
    assert summarize_network_samples([{}])['sample_minimum_redundancy_range'] is None


def assessment_fixture():
    """Ошибка выбранного состава при четырёх доступных станциях; L3 задан double."""
    from optimization.test_block_search import fixture
    from mission_planner.domain import DynamicConstraintFeedback, TwinRunResult, Violation, SyntheticDataset, ScienceEvaluation
    from mission_planner.plugins.scheduler.checker import check_schedule
    value=fixture(); value.scenario.config['stations'].append(dict(value.scenario.config['stations'][0],station_id='spare'))
    # В тесте проверяется только structural certificate и канал assessment.
    plan=value.initial_schedule; plan.blocks=[]; plan.scenario=value.scenario
    plan.scenario.config['locked_actions']=[]
    for action in plan.actions: action.locked=False; action.block_id=None
    plan=check_schedule(plan)
    assert plan.status=='FEASIBLE'
    spec=SimpleNamespace(to_dict=lambda:{'fixture':'station-count-error'})
    twin=SimpleNamespace(spec=spec,simulate_nominal=lambda schedule,seed: TwinRunResult(name='failed',schedule=schedule.clone(),success=False,
        feedback=DynamicConstraintFeedback(name='feedback',violations=[Violation(name='count',code='STATION_COUNT',message='Выбран неверный состав')])) )
    twin.exposure_actions = lambda schedule: [a.name for a in schedule.actions]
    plan.scenario.profile.observation = plan.scenario.profile.science = ''
    plan = check_schedule(plan)
    observation=SimpleNamespace(spec=spec,exposure_actions=lambda schedule:[a.name for a in schedule.actions],
        generate=lambda execution,seed:SyntheticDataset(name='empty',scenario=execution.schedule.scenario,schedule_hash='fixture'))
    science=SimpleNamespace(spec=spec,infer=lambda data:ScienceEvaluation(name='empty'))
    from mission_planner.app.extensions import ApplicationPlugin
    from mission_planner.physics.antenna.antenna_network import attach_network_availability
    scheduler=SimpleNamespace(check=lambda schedule, **kwargs: check_schedule(schedule, dynamics=kwargs.get('dynamics',True)))
    plugin=ApplicationPlugin(name='count-fixture', assessment_annotations=(attach_network_availability,))
    registry=SimpleNamespace(application_plugins=lambda:(plugin,), resolve=lambda kind,scenario:dict(scheduler=scheduler,twin=twin,observation=observation,science=science)[kind])
    return plan,registry


def test_station_count_error_does_not_prove_network_bottleneck():
    from mission_planner.plugins.twin.uncertainty import assess_ensemble
    plan,registry=assessment_fixture()
    report=assess_ensemble(plan,registry,{'seed':7,'samples_per_stratum':1})
    assert report['failure_mode_counts']=={'STATION_COUNT':1}
    assert report['structural_redundancy']==1 and report['metric_units']['structural_redundancy']=='1'
    assert not report['strata'][0]['structural_bottleneck']
    assert report['strata'][0]['sample_minimum_redundancy_range']==[1,1]
    assert 'intervals' not in report['samples'][0]['network_availability']


def test_fault_realization_uses_changed_network_and_preserves_nominal_and_cache():
    from mission_planner.plugins.twin.uncertainty import assess_ensemble
    plan,registry=assessment_fixture()
    first=plan.scenario.config['stations'][0]
    first['observation_unavailable']=[]
    from mission_planner.plugins.scheduler.checker import check_schedule
    plan=check_schedule(plan)
    config={'seed':7,'samples_per_stratum':1,'fault_strata':[{'name':'overlap','probability':1.,
        'changes':[{'path':['stations',0,'observation_unavailable'],'value':[[3.,10.]]}]}]}
    cache={}; result=assess_ensemble(plan,registry,config,_sample_cache=cache)
    assert result['structural_redundancy']==1
    sample=result['samples'][0]['network_availability']
    assert sample['structural_redundancy']==0 and sample['bottleneck_duration_s']==7.
    assert result['strata'][0]['structural_zero_redundancy']
    assert plan.scenario.config['stations'][0]['observation_unavailable']==[]
    registry.resolve('twin',plan.scenario).simulate_nominal=lambda *a,**k:pytest.fail('Кэш не должен запускать L3 повторно')
    cached=assess_ensemble(plan,registry,config,_sample_cache=cache)
    assert cached['new_runs']==0 and cached['samples'][0]['network_availability']==sample


def test_failed_f1_still_returns_count_boundary_without_monte_carlo():
    from mission_planner.app.fidelity import assess_fidelity
    plan,registry=assessment_fixture()
    result=assess_fidelity(plan,registry,{'seed':7},{'stages':[{'tier':'F2','samples_per_stratum':1}]})
    assert result['fidelity']=='F1' and result['n_runs']==0
    assert result['structural_redundancy']==1 and result['network_availability']['structural_bottleneck'] is False


def test_scenario_and_analysis_interval_boundaries_are_explicit():
    value=scene();value.scenario='spacecraft'
    with pytest.raises(PlannerError,match='SCENARIO_UNSUPPORTED'):network_availability(value)
    for begin in (-1.,10.,float('nan'),True):
        with pytest.raises(PlannerError,match='NETWORK_AVAILABILITY_INVALID'):network_availability(scene(),begin_s=begin)
