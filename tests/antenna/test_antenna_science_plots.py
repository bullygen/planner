"""A23: сохранённые 3–6 уравнений и три скана; без реальных кампаний/MC/GDS."""

from types import SimpleNamespace as NS
import numpy as np
import pytest

from mission_planner.domain import Action, EnsembleResult, ScienceEvaluation, ScheduleCandidate
from mission_planner.errors import PlannerError
from mission_planner.plugins.science.astrometry.antennaarray import FisherScienceEngine
from mission_planner.plugins.science.antenna.antenna_metrics import eop_information_curve
from mission_planner.plugins.science.antenna.antenna_progress import observation_progress
from mission_planner.plugins.science.antenna.antenna_statistics import summarize_eop_errors
from mission_planner.adapters.web.plots import render_plot
from antenna.test_antenna_metrics import correlated_data
from antenna.test_antenna_statistics import error_row


def linear_data(*, thresholds=False):
    data=correlated_data()
    if not thresholds:data.scenario.config['science'].pop('eop_sigma_thresholds')
    data.arrays.update(residual=[0.]*6,truth_scaled=[0.]*3,parameter_names=['xp_rad','yp_rad','ut1_s'])
    return data


def progress_fixture():
    scenario=correlated_data().scenario
    actions=[Action(name=str(i),goal_id=str(i),target_id='source-'+str(i),kind='science_scan',
        resources=['A','B','C'],start_s=10.*i,duration_s=5.) for i in range(3)]
    execution=NS(schedule=NS(scenario=scenario,actions=actions),executed_actions=actions[:2])
    return observation_progress(execution,[{'scan_id':'0'}]*3)


def error_summary():
    return summarize_eop_errors([error_row(.2,[1.,2.,3.]),error_row(.6,[3.,2.,1.]),
                                error_row(.2,[100.,100.,100.],identifiable=False)],.95)


def test_curve_without_thresholds_preserves_gls_information_and_no_false_goal():
    data=linear_data(); science=FisherScienceEngine().infer(data)
    report=science.inference['information_accumulation']
    assert report['status']=='not_configured' and report['time_to_threshold_s'] is None
    assert report['thresholds']=={} and report['includes_prior']
    assert [r['time_s'] for r in report['curve']]==[0.,10.,20.]
    for row,count in zip(report['curve'],[0,3,6]):
        a=np.array(data.arrays['design'])[:count];c=np.array(data.arrays['covariance'])[:count,:count]
        expected=np.eye(3)/100.+a.T@np.linalg.solve(c,a)
        np.testing.assert_allclose(row['fisher_eop_scaled'],expected,rtol=1e-12,atol=1e-16)
        assert row['fisher_logdet_scaled']==pytest.approx(np.linalg.slogdet(expected)[1])
        assert row['threshold_reached'] is None
    assert report['curve'][-1]['fisher_logdet_scaled']==pytest.approx(science.metrics['fisher_logdet_scaled'])
    for key,value in report['curve'][-1]['sigma'].items():assert value==pytest.approx(science.metrics[key])


def test_nuisance_marginalization_and_compact_ensemble_keep_same_science():
    data=linear_data(thresholds=True)
    # Четвёртый nuisance коррелирует с xp, но отделяется prior.
    data.arrays['design']=np.column_stack((data.arrays['design'],np.arange(6)/10)).tolist()
    data.arrays['parameter_scales']=[1.,1.,1.,1.]
    data.arrays['parameter_names'].append('clock_offset:A');data.arrays['truth_scaled'].append(0.)
    data.scenario.config['science']['prior_covariance_scaled']=(np.eye(4)*100.).tolist()
    engine=FisherScienceEngine();full=engine.infer(data);compact=engine.infer(data,retain_curve=False)
    np.testing.assert_allclose(full.inference['information_accumulation']['curve'][-1]['fisher_eop_scaled'],full.inference['fisher_effective_scaled'])
    assert full.metrics==compact.metrics
    for key in ['estimate','covariance','truth']:assert full.inference[key]==compact.inference[key]
    assert compact.inference['information_accumulation']['curve']==[]
    assert compact.inference['information_accumulation']['status']==full.inference['information_accumulation']['status']
    assert 'observation_progress' not in compact.inference


def test_singular_prefix_is_unknown_not_zero_and_future_data_do_not_leak():
    data=linear_data();data.scenario.config['science'].pop('prior_covariance_scaled')
    data.arrays['design'][:3]=[[1.,0.,0.]]*3
    report=eop_information_curve(data)
    assert report['curve'][1]['sigma'] is None and report['curve'][1]['fisher_logdet_scaled'] is None
    data.arrays['design'][3:]=(np.eye(3)*99).tolist()
    assert eop_information_curve(data)['curve'][1]==report['curve'][1]
    data.records=[{} for _ in data.records]
    assert eop_information_curve(data)['status']=='timing_unavailable'
    data.scenario.config['science']['eop_sigma_thresholds']={'sigma_xp_rad':1.,'sigma_yp_rad':1.,'sigma_ut1_s':1.}
    with pytest.raises(PlannerError,match='EOP_THRESHOLD_INVALID'):eop_information_curve(data)


def test_network_progress_distinguishes_execution_observation_and_baselines():
    report=progress_fixture();rows=report['scans']
    assert [r['successful'] for r in rows]==[True,False,False]
    assert [r['physically_executed'] for r in rows]==[True,True,False]
    assert [r['baseline_delays'] for r in rows]==[3,0,0]
    assert len(rows)==3 and report['schema_version']=='antenna-progress-1.0'
    from matplotlib.figure import Figure
    from mission_planner.plugins.science.astrometry.antenna_science_view import draw_progress
    figure=Figure();axis=figure.subplots()
    draw_progress(figure,axis,ScienceEvaluation(name='progress',inference={'observation_progress':report}),'antenna_progress')
    assert [line.get_ydata()[-1] for line in axis.lines]==[3,1,3,2]
    assert all(line.get_xdata()[-1]==report['horizon_s'] for line in axis.lines)


def test_weighted_ecdf_uses_identifiable_probability_mass_and_combines_ties():
    report=error_summary()['error_distributions']
    assert report['identifiable_probability_mass']==pytest.approx(.8) and report['sample_count']==2
    xp=report['parameters']['xp_rad'];yp=report['parameters']['yp_rad']
    assert xp['unit']=='rad' and xp['errors']==pytest.approx([1e-9,3e-9])
    assert xp['cumulative_probability']==pytest.approx([.25,1.])
    assert yp['errors']==pytest.approx([2e-9]) and yp['cumulative_probability']==[1.]
    assert report['parameters']['ut1_s']['unit']=='s'


@pytest.mark.parametrize('kind',['eop_information','eop_fisher','antenna_progress','antenna_scan_counts','antenna_sources','antenna_time','eop_errors','antenna_retention'])
def test_new_plots_render_only_saved_data(kind):
    if kind=='eop_errors':entity=EnsembleResult(name='errors',schedule_hash='fixture',summary={'inference':error_summary()})
    elif kind=='antenna_retention':
        entity=EnsembleResult(name='recovery',schedule_hash='fixture',summary={'schema':'antenna-recovery-1.0'},
                              samples=[{'case':'ok','science_retention':.5},{'case':'unknown','science_retention':None}])
    else:
        entity=FisherScienceEngine().infer(linear_data())
        entity.inference['observation_progress']=progress_fixture()
    assert render_plot(entity,kind).startswith(b'\x89PNG')


def test_targeted_http_hydration_never_loads_ensemble_samples_or_twin_telemetry(tmp_path,monkeypatch):
    from fastapi.testclient import TestClient
    from mission_planner.adapters.web.api import create_app
    from mission_planner.domain import PlanEvaluation, TwinRunResult, DynamicConstraintFeedback, Goals
    from mission_planner.storage import ProjectStore
    from mission_planner.storage.payloads import externalize,hydrate
    app=create_app(tmp_path,allow_insecure_lan=True,allowed_hosts=['testserver'])
    app.state.auth.create_user('operator','small-plot-password','admin',bootstrap=True)
    store=ProjectStore(tmp_path);project=store.create('plots')
    ensemble=EnsembleResult(name='errors',schedule_hash='fixture',summary={'inference':error_summary()},samples=[{'must_not_load':'MC'}])
    saved=externalize(ensemble,store,project.name,threshold_bytes=1)
    assert saved.samples==[] and saved.summary['inference']['error_distributions']['parameters']=={}
    assert hydrate(saved,store,project.name).to_dict()==ensemble.to_dict()
    project.add_item(saved)
    data=linear_data();plan=ScheduleCandidate(name='plan',scenario=data.scenario,goals=Goals(name='empty'),state_trace=[{'must_not_load':'old'}])
    evaluation=PlanEvaluation(name='science',schedule=plan,feasible=True,science=FisherScienceEngine().infer(data),
        twin=TwinRunResult(name='twin',schedule=plan.clone(),success=True,feedback=DynamicConstraintFeedback(name='ok'),telemetry=[{'must_not_load':'L3'}]))
    project.add_item(externalize(evaluation,store,project.name,threshold_bytes=1));store.save(project.name,project)
    original=ProjectStore.read_artifact;reads=[]
    def guarded(self,project_id,ref):
        reads.append(ref.role)
        assert ref.role in {'eop-error-ecdf-1.0.parameters','ScienceEvaluation.inference'}
        return original(self,project_id,ref)
    monkeypatch.setattr(ProjectStore,'read_artifact',guarded)
    with TestClient(app) as client:
        assert client.get('/api/projects/plots/objects/errors/plot/eop_errors').status_code==401
        assert client.post('/api/session/login',json={'username':'operator','password':'small-plot-password'}).status_code==200
        for name,kind in [('errors','eop_errors'),('science','eop_fisher')]:
            response=client.get(f'/api/projects/plots/objects/{name}/plot/{kind}')
            assert response.status_code==200,response.text
            assert response.content.startswith(b'\x89PNG')
    assert reads==['eop-error-ecdf-1.0.parameters','ScienceEvaluation.inference']


def test_time_union_avoids_station_multiplicity_and_preserves_idle_identity():
    scenario=linear_data().scenario;scenario.horizon_s=20.
    actions=[Action(name=str(i),goal_id=str(i),target_id='s',kind='science_scan',resources=['A','B','C'],
                    start_s=5.+i,duration_s=5.) for i in range(2)]
    execution=NS(schedule=NS(scenario=scenario,actions=actions),executed_actions=actions,
                 telemetry=[{'action_id':'0','slew_start_s':0.,'slew_duration_s':5.},
                            {'action_id':'0','slew_start_s':0.,'slew_duration_s':3.}])
    progress=observation_progress(execution,[{'scan_id':'0'}]*3)
    assert progress['network_time'][-1]=={'time_s':20.,'busy_s':11.,'idle_s':9.,'science_s':5.}
    for row in progress['network_time']:assert row['busy_s']+row['idle_s']==row['time_s']


def test_retention_unknown_is_annotation_without_zero_bar():
    from matplotlib.figure import Figure
    from mission_planner.plugins.science.astrometry.antenna_science_view import draw_retention
    data=EnsembleResult(name='recovery',schedule_hash='fixture',summary={'schema':'antenna-recovery-1.0'},
        samples=[{'case':'known','science_retention':.5},{'case':'unknown','science_retention':None}])
    figure=Figure();axis=figure.subplots();draw_retention(figure,axis,data)
    assert len(axis.patches)==1 and axis.patches[0].get_height()==.5
    assert [t.get_text() for t in axis.texts]==['Не определено']


def test_reject_corrupted_cdf_and_do_not_guess_units():
    value=error_summary()['error_distributions']
    value['parameters']['xp_rad']['cumulative_probability']=[.5,.4]
    with pytest.raises(PlannerError,match='EOP_ENSEMBLE_INVALID'):render_plot(value,'eop_errors')
    value=error_summary()['error_distributions'];value['parameters']['xp_rad']['unit']='mas'
    with pytest.raises(PlannerError,match='EOP_ENSEMBLE_INVALID'):render_plot(value,'eop_errors')


def test_progress_includes_completed_history_once_and_rejects_unknown_measurement(monkeypatch):
    import mission_planner.plugins.science.antenna.antenna_progress as module
    scenario=linear_data().scenario
    past=Action(name='past',goal_id='past',target_id='s',kind='science_scan',start_s=0.,duration_s=5.,resources=['A','B','C'])
    future=Action(name='future',goal_id='future',target_id='s',kind='science_scan',start_s=10.,duration_s=5.,resources=['A','B','C'])
    monkeypatch.setattr(module,'completed_history_actions',lambda scenario:[past])
    execution=NS(schedule=NS(scenario=scenario,actions=[future]),executed_actions=[past,future])
    report=observation_progress(execution,[{'scan_id':'past'}]*3+[{'scan_id':'future'}]*3)
    assert [r['scan_id'] for r in report['scans']]==['past','future']
    with pytest.raises(PlannerError,match='ANTENNA_PROGRESS_INVALID'):
        observation_progress(execution,[{'scan_id':'not-executed'}])
