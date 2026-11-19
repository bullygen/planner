"""A23: сохранённые 3–6 уравнений и три скана; без реальных кампаний/MC/GDS."""

from types import SimpleNamespace as NS
import pytest

from planner.domain import Action, EnsembleResult, ScheduleCandidate
from planner.errors import PlannerError
from planner.plugins.science.astrometry.antennaarray import FisherScienceEngine
from planner.plugins.science.antenna.antenna_progress import observation_progress
from planner.plugins.science.antenna.antenna_statistics import summarize_eop_errors
from aps_app.adapters.web.plots import render_plot
from tests.app.antenna.test_antenna_metrics import correlated_data
from tests.app.antenna.test_antenna_statistics import error_row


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
    from aps_app.adapters.web.api import create_app
    from planner.domain import PlanEvaluation, TwinRunResult, DynamicConstraintFeedback, Goals
    from planner.storage import ProjectStore
    from planner.storage.payloads import externalize,hydrate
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


def test_reject_corrupted_cdf_and_do_not_guess_units():
    value=error_summary()['error_distributions']
    value['parameters']['xp_rad']['cumulative_probability']=[.5,.4]
    with pytest.raises(PlannerError,match='EOP_ENSEMBLE_INVALID'):render_plot(value,'eop_errors')
    value=error_summary()['error_distributions'];value['parameters']['xp_rad']['unit']='mas'
    with pytest.raises(PlannerError,match='EOP_ENSEMBLE_INVALID'):render_plot(value,'eop_errors')
