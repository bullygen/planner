"""Сводка и просмотр отказов: готовые строки и буквальный oracle, без миссий."""

from copy import deepcopy
import json
from types import SimpleNamespace as NS

import pytest

from mission_planner.domain import EnsembleResult, MissionProject
from mission_planner.domain.plans import schedule_hash
from mission_planner.errors import PlannerError
from mission_planner.plugins.twin.failure_comparison import group, report
from mission_planner.plugins.twin.failure_comparison_task import comparison_view, FailureComparison

SPECS = [{'name':'delay','metric':'duration','direction':'min','unit':'s'},
         {'name':'completion','metric':'completion','direction':'max','unit':'1'}]


def snapshot(identity='fixture'):
    rows = [dict(success=index==0,execution_success=True,observation_success=index==0,
        failure_modes=[] if index==0 else ['DATA_LOSS','DATA_LOSS'], science_degradation={
            'delay': {'reference':10.,'realized':12.+index,'signed_loss':2.+index},
            'completion':{'reference':1.,'realized':.5,'signed_loss':.5}}) for index in range(2)]
    return report(identity,'stratified_monte_carlo',SPECS,
        [group('nominal / outage',.25,rows,SPECS,interval=[.1,.9])])


def test_compact_projection_counts_each_failure_once_and_preserves_units_and_directions():
    saved = snapshot(); before = deepcopy(saved)
    g = saved['groups'][0]
    assert g['failure_counts'] == {'DATA_LOSS': 1}
    assert g['science']['delay'] == {'reference_mean':10.,'realized_mean':12.5,'signed_loss_mean':2.5,'samples':2,'paired_samples':2}
    view = comparison_view({'failure_comparison':saved},'fixture',source='saved',metric='completion')
    assert view['selected_metric'] == SPECS[1]
    assert view['rows'][0]['science']['signed_loss_mean'] == .5
    assert view['rows'][0]['status_counts']['execution_success'] == {'known':2,'successes':2}
    assert saved == before


def test_missing_pair_prevents_full_mean_even_in_zero_probability_stratum():
    rows = [{'success':True,'science_degradation':{'delay':{'reference':2.,'realized':1.,'signed_loss':-1.}}},
            {'success':False,'science_degradation':{'delay':{'reference':2.,'realized':None,'signed_loss':None}}}]
    g = group('zero weight',0.,rows,SPECS[:1])
    assert g['science']['delay'] == {'reference_mean':None,'realized_mean':None,'signed_loss_mean':None,'samples':2,'paired_samples':1}
    assert g['status_counts']['execution_success'] == {'known':0,'successes':0}
    assert group('improvement',1.,rows[:1],SPECS[:1])['science']['delay']['signed_loss_mean'] == -1.


def test_page_and_one_metric_do_not_copy_large_unselected_values():
    saved = snapshot(); saved['groups'] += [deepcopy(saved['groups'][0]) for _ in range(3)]
    saved['groups'][2]['name'] = 'selected'
    class Unreadable:
        def __deepcopy__(self,memo): pytest.fail('Не копировать чужую страницу или payload')
    saved['groups'][0]['science']['delay'] = Unreadable()
    summary = {'failure_comparison':saved,'inference':Unreadable()}
    view = comparison_view(summary,'fixture',source='archive',offset=2,limit=1)
    assert view['total'] == 4 and [row['name'] for row in view['rows']] == ['selected']
    assert 'inference' not in view


@pytest.mark.parametrize('change,code', [
    (lambda s:s.update(schedule_hash='other'),'REPORT_SOURCE_MISMATCH'),
    (lambda s:s.update(schema='unknown'),'COMPARISON_DATA_INVALID'),
    (lambda s:s['groups'][0].update(probability=float('nan')),'COMPARISON_DATA_INVALID'),
    (lambda s:s['groups'][0].update(samples=True),'COMPARISON_DATA_INVALID'),
    (lambda s:s['groups'][0]['status_counts']['success'].update(successes=3),'COMPARISON_DATA_INVALID'),
    (lambda s:s['groups'][0]['science']['delay'].update(paired_samples=1),'COMPARISON_DATA_INVALID'),
    (lambda s:s['groups'][0]['science']['delay'].update(reference_mean=float('nan')),'METRIC_VALUE_INVALID'),
    (lambda s:s['metrics'][0].update(unit='not-a-unit'),'UNIT_INVALID'),
    (lambda s:s['groups'][0].update(conditional_success_interval=[.9,.1]),'COMPARISON_DATA_INVALID'),
])
def test_invalid_saved_evidence_is_not_rendered_as_success(change,code):
    saved = snapshot(); change(saved)
    with pytest.raises(PlannerError,match=code): comparison_view({'failure_comparison':saved},'fixture',source='saved')


@pytest.mark.parametrize('arguments',[{'offset':True},{'limit':0},{'limit':101},{'metric':'absent'}])
def test_invalid_page_or_unknown_metric_is_explicit(arguments):
    with pytest.raises(PlannerError,match='COMPARISON_PAGE_INVALID'):
        comparison_view({'failure_comparison':snapshot()},'fixture',source='saved',**arguments)


def test_legacy_result_is_unavailable_without_reinterpreting_global_statistics():
    view = comparison_view({'success_probability':1.,'science_loss.delay.mean':0.},'fixture',source='old')
    assert view['status'] == 'not_recorded' and not view['rows'] and view['reason']


def test_real_mc_aggregation_and_recovery_publish_compact_comparison_without_physics():
    from application.test_science_degradation import fixture
    from application.test_science_degradation import configuration
    from mission_planner.plugins.twin.uncertainty import assess_ensemble
    from application.test_recovery import laboratory
    from mission_planner.plugins.twin.recovery import assess_recovery
    plan, registry = fixture(); config = configuration()
    result = assess_ensemble(plan,registry,config)
    view = comparison_view(result,schedule_hash(plan),source='mc')
    assert len(view['rows']) == 2
    assert view['rows'][0]['science']['signed_loss_mean'] == 0.
    assert view['rows'][1]['science']['signed_loss_mean'] == pytest.approx(2000.)
    assert view['selected_metric']['unit'] == 'ms'
    assert view['rows'][1]['conditional_success_interval'] == result['strata'][1]['conditional_success_interval']
    plan, registry, config = laboratory()
    result = assess_recovery(plan,registry,config)
    view = comparison_view(result,schedule_hash(plan),source='recovery')
    assert view['method'] == 'finite_weighted_event_scenarios'
    assert all(row['conditional_success_interval'] is None for row in view['rows'])
    assert view['rows'][1]['status_counts']['repair_success'] == {'known':1,'successes':1}
    assert view['rows'][1]['science']['signed_loss_mean'] == pytest.approx(2000.)


def test_public_task_matches_exact_plan_and_rejects_wrong_ensemble_without_new_operation():
    from mission_planner.app.manipulator import MissionPlanner
    from fixtures.saved_evaluations import spacecraft_evaluation as fixture
    evaluation=fixture(); identity=schedule_hash(evaluation.schedule)
    mc=EnsembleResult(name='mc',schedule_hash=identity,summary={'failure_comparison':snapshot(identity)})
    project=MissionProject(name='view');project.add_item(evaluation);project.add_item(mc)
    planner=MissionPlanner(project)
    before=project.fingerprint()
    result=planner.run_task(evaluation,task='failure_comparison',ensemble_name='mc',offset='0',limit='1')
    assert result['source']=='mc' and result['rows'][0]['science']['reference_mean']==10.
    assert project.fingerprint()==before and 'failure_comparison' not in planner.describe_operations()
    evaluation.robustness=deepcopy(mc.summary)
    assert FailureComparison(planner).execute(evaluation,{})['status']=='recorded'
    planner.project.get_item('mc').schedule_hash='other'
    with pytest.raises(PlannerError,match='REPORT_SOURCE_MISMATCH'):
        FailureComparison(planner).execute(evaluation,{'ensemble_name':'mc'})
    with pytest.raises(PlannerError,match='COMPARISON_PAGE_INVALID'):
        FailureComparison(planner).execute(evaluation,{'extra':1})
    with pytest.raises(PlannerError,match='COMPARISON_PAGE_INVALID'):
        FailureComparison(planner).execute(mc,{'ensemble_name':'mc'})


def test_http_reader_and_externalized_samples_never_load_blobs_or_start_engines(tmp_path,monkeypatch):
    from fastapi.testclient import TestClient
    from mission_planner.adapters.web.api import create_app
    from mission_planner.app.registry import EngineRegistry
    from mission_planner.storage.payloads import externalize
    app=create_app(tmp_path,allow_insecure_lan=True,allowed_hosts=['testserver'])
    app.state.auth.create_user('operator','fixture-password','admin',bootstrap=True)
    store=app.state.store;project=store.create('comparison')
    mc=EnsembleResult(name='mc',schedule_hash='fixture',summary={'failure_comparison':snapshot()},samples=[{'large':'must_not_read'}])
    project.add_item(externalize(mc,store,project.name,threshold_bytes=1));store.save(project.name,project)
    before=project.fingerprint()
    def forbidden(*args,**kwargs):pytest.fail('Просмотр не должен читать blobs или вызывать модели')
    monkeypatch.setattr(type(store),'read_artifact',forbidden)
    monkeypatch.setattr(EngineRegistry,'resolve',forbidden)
    with TestClient(app) as client:
        url='/api/projects/comparison/objects/mc/tasks/failure_comparison'
        assert client.get(url).status_code==401
        assert client.post('/api/session/login',json={'username':'operator','password':'fixture-password'}).status_code==200
        response=client.get(url+'?metric=delay&limit=1')
        assert response.status_code==200 and response.json()['rows'][0]['science']['signed_loss_mean']==2.5
        assert 'must_not_read' not in response.text
        fragment=client.get('/api/extensions/failure_comparison/failure-comparison.html')
        assert fragment.status_code==200 and 'Сравнение отказов' in fragment.text
        module=client.get('/api/extensions/failure_comparison/failure-comparison.js')
        assert module.status_code==200
    assert store.open(project.name).fingerprint()==before
