"""КРСДБ §25: сохранённые малые данные; никаких запусков L2–L4 или сети."""

import json
from importlib.resources import files

import jsonschema
import pytest

from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import (Action, DynamicConstraintFeedback, EngineProfile, EngineSpec, EnsembleResult,
    Goals, PlanEvaluation, ScenarioSnapshot, ScheduleCandidate, ScienceEvaluation, TwinRunResult)
from mission_planner.domain.plans import schedule_hash
from mission_planner.errors import PlannerError
from mission_planner.scenarios.svlbi_report import svlbi_plan_report


def fixture():
    """Числа заданы буквально: тест экспорта не изображает научный эксперимент."""
    scenario = ScenarioSnapshot(name='fixture', scenario='svlbi', frame='ICRF',
        epoch_utc='2026-01-01T00:00:00Z', horizon_s=10., time_quantum_s=1., seed=17,
        profile=EngineProfile(name='fixture'), config={})
    action = Action(name='scan', goal_id='scan', target_id='q', kind='science_scan', start_s=0., duration_s=5.)
    schedule = ScheduleCandidate(name='plan', scenario=scenario, goals=Goals(name='goals'),
        actions=[action], status='FEASIBLE', diagnostics={'check_level': 'dynamics'},
        state_trace=[{'must_not_load': 'state'}])
    schedule.checked_hash = schedule_hash(schedule)
    twin = TwinRunResult(name='twin', schedule=schedule.clone(), success=True,
        executed_actions=[action.clone()], feedback=DynamicConstraintFeedback(name='feedback',
            resource_profiles=[{'must_not_load': 'resources'}]), telemetry=[{'must_not_load': 'telemetry'}],
        final_state={'t_s': 10., 'resources': {'battery_charge_ah': 7200., 'storage_used_bytes': [8., 16.],
                     'sent_bytes': [1., 2.], 'temperature_k': 4., 'thermal_status': 'model_fixture'}},
        telemetry_units={'battery_charge_ah': 'A s', 'storage_used_bytes': 'bit', 'temperature_k': 'K'},
        metrics={'downlinked_bytes': 800., 'minimum_battery_charge_ah': 3600., 'minimum_memory_free_bytes': 64.,
                 'maximum_wheel_momentum_fraction': .5, 'minimum_wheel_1_margin_nms': 2.},
        metric_units={'downlinked_bytes': 'bit', 'minimum_battery_charge_ah': 'A s',
                      'minimum_memory_free_bytes': 'byte', 'maximum_wheel_momentum_fraction': '1',
                      'minimum_wheel_1_margin_nms': 'N m s'},
        fidelity='literal_fixture', applicability=['Искусственные сохранённые числа'],
        provenance={'engine': EngineSpec(name='old-twin', kind='twin', plugin_id='soap', plugin_version='recorded-1', implementation_digest='a'*64),
                    'soap_result': {'must_not_load': 'native payload'}})
    science = ScienceEvaluation(name='science', metrics={'image_nrmse': .2}, metric_units={'image_nrmse': '1'},
        inference={'must_not_load': 'image'}, provenance={'schedule_hash': schedule.checked_hash},
        fidelity='literal_fixture')
    return PlanEvaluation(name='evaluation', schedule=schedule, feasible=True, twin=twin, science=science,
        objectives={'image_nrmse': .2, 'uv_quality': 0.}, objective_units={'image_nrmse': '1', 'uv_quality': '1'},
        objective_uncertainty={'image_nrmse': {'interval': [.1, .3]}})


def ensemble(evaluation):
    return EnsembleResult(name='mc', schedule_hash=schedule_hash(evaluation.schedule), configuration={},
        summary={'success_probability': .75, 'metric_units': {'success_probability': '1'}, 'n_runs': 4},
        samples=[{'must_not_load': 'samples'}])


def schema():
    """Читать именно ресурс установленного пакета, а не копию исходников."""
    return json.loads(files('mission_planner.scenarios').joinpath('schemas/svlbi-plan-result-1.0.schema.json').read_text())


def test_report_matches_schema_and_keeps_values_units_provenance_without_mutation():
    evaluation = fixture(); before = evaluation.to_dict()
    report = svlbi_plan_report(evaluation, ensemble=ensemble(evaluation))
    jsonschema.Draft202012Validator(schema()).validate(report)
    assert json.loads(json.dumps(report, allow_nan=False)) == report
    assert report['feasibility']['ok']
    assert report['resources']['battery']['minimum_charge_ah'] == 1.
    assert report['resources']['battery']['final_charge_ah'] == 2.
    assert report['resources']['memory']['used_bytes_by_group'] == [1., 2.]
    assert report['resources']['thermal']['final_temperature_k'] == 4.
    assert report['resources']['momentum']['minimum_margins_nms']['minimum_wheel_1_margin_nms'] == 2.
    path = 'resources.momentum.minimum_margins_nms.minimum_wheel_1_margin_nms'
    assert report['metric_units'][path] == 'N m s'
    assert report['metric_provenance'][path]['source'] == 'twin.metrics.minimum_wheel_1_margin_nms'
    assert report['run_metadata']['recorded_engines']['twin']['plugin_version'] == 'recorded-1'
    assert report['run_metadata']['l4_schedule_identity'] == 'confirmed'
    assert report['objective_uncertainty']['image_nrmse']['interval'] == [.1, .3]
    assert report['robustness']['source_ref'] == 'mc'
    assert report['robustness']['summary']['n_runs'] == 4
    assert evaluation.to_dict() == before
    assert 'must_not_load' not in json.dumps(report)


def test_unknown_objectives_channels_and_ranking_are_not_invented():
    report = svlbi_plan_report(fixture())
    assert report['objectives']['uv_quality'] == 0.  # Измеренный ноль сохраняется.
    assert report['objectives']['image_nrmse'] == .2
    assert report['science_summary']['metrics']['image_nrmse'] == .2
    assert report['objectives']['image_quality_proxy'] is None
    assert report['objectives']['science_score'] is None
    assert report['objectives']['robustness_score'] is None
    assert report['downlink'] == {'bytes_a': None, 'bytes_b': None, 'unique_bytes': 100., 'input_bytes': None, 'unique_fraction': None}
    assert report['metric_provenance']['downlink.bytes_a']['status'] == 'unavailable'
    assert report['metric_provenance']['objectives.science_score']['reason']
    assert report['bottlenecks'] == [] and report['bottlenecks_status'] == 'not_computed'
    assert report['robustness']['status'] == 'not_run'


def test_measured_channel_bytes_and_embedded_robustness_are_preserved():
    evaluation = fixture()
    evaluation.twin.metrics.update(downlink_a_bytes=800., downlink_b_bytes=0., downlink_input_bytes=1600., downlinked_input_fraction=.5)
    evaluation.twin.metric_units.update(downlink_a_bytes='bit', downlink_b_bytes='byte', downlink_input_bytes='bit', downlinked_input_fraction='1')
    evaluation.robustness = {'success_probability': 0., 'metric_units': {'success_probability': '1'}}
    report = svlbi_plan_report(evaluation)
    assert report['downlink'] == {'bytes_a': 100., 'bytes_b': 0., 'unique_bytes': 100., 'input_bytes': 200., 'unique_fraction': .5}
    assert report['robustness']['status'] == 'recorded'
    assert report['robustness']['summary']['success_probability'] == 0.


@pytest.mark.parametrize('source', ['twin', 'science', 'ensemble', 'changes'])
def test_mixed_schedule_versions_are_rejected(source):
    evaluation = fixture(); options = {}
    if source == 'twin':
        evaluation.twin.schedule.actions[0].start_s = 1.
    elif source == 'science':
        evaluation.science.provenance['schedule_hash'] = 'different'
    elif source == 'changes':
        evaluation.provenance['decision_changes'] = {'schema': 'decision-changes-1.0', 'schedule_hash': 'different'}
    else:
        value = ensemble(evaluation); value.schedule_hash = 'different'; options['ensemble'] = value
    with pytest.raises(PlannerError, match='REPORT_SOURCE_MISMATCH'):
        svlbi_plan_report(evaluation, **options)


@pytest.mark.parametrize('raw,unit', [(True, 'byte'), (float('nan'), 'byte'), (1., None), (1., 'kg')])
def test_invalid_numbers_and_units_are_not_exported(raw, unit):
    evaluation = fixture()
    evaluation.twin.metrics['downlinked_bytes'] = raw
    evaluation.twin.metric_units['downlinked_bytes'] = unit
    with pytest.raises(PlannerError):
        svlbi_plan_report(evaluation)


def test_failed_stale_and_missing_stages_remain_explicit():
    evaluation = fixture(); evaluation.twin.success = False
    report = svlbi_plan_report(evaluation)
    assert not report['feasibility']['ok']
    assert report['execution']['final_state'] == evaluation.twin.final_state
    evaluation.twin.success = True; evaluation.schedule.checked_hash = None
    report = svlbi_plan_report(evaluation)
    assert not report['feasibility']['ok']
    assert report['feasibility']['schedule_confirmation_error'] == 'PLAN_RECHECK_REQUIRED'
    evaluation.twin = None; evaluation.science = None
    report = svlbi_plan_report(evaluation)
    assert report['feasibility']['l3_success'] is None
    assert report['execution']['final_state'] is None
    assert report['downlink']['unique_bytes'] is None
    assert report['run_metadata']['l4_schedule_identity'] == 'not_recorded'


def test_unrecorded_l4_identity_and_wrong_scenario_do_not_claim_confirmation():
    evaluation = fixture(); evaluation.science.provenance = {}
    assert svlbi_plan_report(evaluation)['run_metadata']['l4_schedule_identity'] == 'not_recorded'
    evaluation.schedule.scenario.scenario = 'spacecraft'
    with pytest.raises(PlannerError, match='REPORT_SCENARIO_MISMATCH'):
        svlbi_plan_report(evaluation)


def test_msb_and_authenticated_http_export_do_not_load_payloads_or_run_engines(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from mission_planner.adapters.web.api import create_app
    from mission_planner.app.registry import EngineRegistry
    from mission_planner.storage.payloads import externalize
    app = create_app(tmp_path, allow_insecure_lan=True, allowed_hosts=['testserver'])
    app.state.auth.create_user('operator', 'short-fixture-password', 'admin', bootstrap=True)
    store = app.state.store; project = store.create('reports')
    evaluation = fixture()
    for value in (evaluation, ensemble(evaluation)):
        project.add_item(externalize(value, store, project.name, threshold_bytes=1))
    store.save(project.name, project)
    def forbidden(*args, **kwargs):
        pytest.fail('Экспорт не читает blobs и не запускает engines')
    monkeypatch.setattr(type(store), 'read_artifact', forbidden)
    monkeypatch.setattr(EngineRegistry, 'resolve', forbidden)
    planner = MissionPlanner(project, artifact_store=store)
    before = project.fingerprint()
    report = planner.run_task(project.get_item('evaluation'), task='svlbi_report', ensemble_name='mc')
    jsonschema.Draft202012Validator(schema()).validate(report)
    assert project.fingerprint() == before
    assert {'state_trace', 'telemetry', 'resource_profiles', 'inference', 'samples'} <= {r['field'] for r in report['artifact_refs']}
    assert report['downlink']['unique_bytes'] == 100.
    with TestClient(app) as client:
        url = '/api/projects/reports/objects/evaluation/tasks/svlbi_report?ensemble_name=mc'
        assert client.get(url).status_code == 401
        assert client.post('/api/session/login', json={'username': 'operator', 'password': 'short-fixture-password'}).status_code == 200
        response = client.get(url)
        assert response.status_code == 200, response.text
        assert response.headers['content-disposition'].endswith('result.json"')
        assert response.json() == report
        fragment = client.get('/api/extensions/svlbi/svlbi-science-details.html')
        assert fragment.status_code == 200
        assert 'id="svlbi-report-export"' in fragment.text
    assert store.open('reports').fingerprint() == before


@pytest.mark.parametrize('attributes', [{'extra': 1}, {'ensemble_name': ''}, {'ensemble_name': 1}])
def test_task_rejects_ignored_arguments(attributes):
    from mission_planner.scenarios.svlbi_report_task import SvlbiReport
    with pytest.raises(PlannerError, match='REPORT_ARGUMENT_INVALID'):
        SvlbiReport(None).run_planevaluation(fixture(), attributes)


def test_export_help_is_scoped_to_svlbi():
    from mission_planner.domain.configuration_help import configuration_help
    fields = [row for row in configuration_help()['entries'] if row['owner'] == 'task:svlbi_report']
    assert len(fields) == 1
    assert fields[0]['scenarios'] == ['svlbi']
    assert fields[0]['path'] == ['ensemble_name']
