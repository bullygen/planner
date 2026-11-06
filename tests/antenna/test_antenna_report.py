"""A25: сохранённые скаляры/версии/ссылки; без GDS, SOAP и новых наблюдений."""

import json
import math
from pathlib import Path

import jsonschema
import pytest

from mission_planner.scenarios.antenna.antenna_report import antenna_plan_report
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import (Action, BlockPlacement, DynamicConstraintFeedback, EnsembleResult,
    Goals, MissionProject, PlanEvaluation, PlanNode, ScenarioSnapshot, ScheduleCandidate,
    ScienceEvaluation, SyntheticDataset, TwinRunResult, EngineProfile)
from mission_planner.domain.plans import schedule_hash
from mission_planner.errors import PlannerError


def fixture():
    scenario = ScenarioSnapshot(frame="ICRF", name='fixture', scenario='antennaarray', epoch_utc='2026-01-01T00:00:00Z',
        horizon_s=30., time_quantum_s=1., profile=EngineProfile(twin="antenna", observation="eop", science="fisher", name='antenna'), seed=7,
        config={'science': {'parameter_scales': [1e-6, 2e-6, .001], 'sky_coverage': {'nside': 2, 'window_s': 30.}},
                'observation_unit': 'network_scan', 'target_observations_per_day': 1400})
    actions = [Action(name='a'+str(i), goal_id='g'+str(i), target_id='q'+str(i), kind='science_scan',
                       start_s=10.*i, duration_s=5., resources=['A', 'B', 'C']) for i in range(3)]
    schedule = ScheduleCandidate(name='plan', scenario=scenario, goals=Goals(name='goals'), actions=actions,
        status='FEASIBLE', repaired_decisions={'preferred_starts_s': {'g0': 0.}}, diagnostics={'check_level': 'dynamics'})
    schedule.checked_hash = schedule_hash(schedule)
    metrics = {'scans_total': 3, 'successful_scans': 2, 'successful_baseline_delays': 5,
        'observations_target_fraction': .4, 'mean_scan_duration_s': 5., 'mean_slew_time_s': 2.,
        'median_source_switch_interval_s': 10., 'p90_source_switch_interval_s': 10.,
        'idle_fraction': .5, 'science_duty_cycle': 1/3, 'mean_stations_per_scan': 3.,
        'minimum_stations_in_successful_scan': 3, 'celestial_occupied_pixel_fraction': 2/48,
        'fisher_logdet_scaled': -7., 'fisher_condition_number': 8., 'sigma_xp_rad': 180.,
        'sigma_yp_rad': 2e-6, 'sigma_ut1_s': .01}
    units = {key: '1' for key in metrics}
    units.update({key: 's' for key in metrics if key.endswith('_s')})
    units.update(sigma_xp_rad='deg', sigma_yp_rad='rad')
    science = ScienceEvaluation(name='science', metrics=metrics, metric_units=units,
        inference={'must_not_load': ['matrix']}, provenance={'model_scope': {'geometry': 'fixture'}},
        applicability=['Искусственные сохранённые числа, без физического расчёта'])
    twin = TwinRunResult(name='twin', schedule=schedule.clone(), success=True, executed_actions=[a.clone() for a in actions[:2]],
        final_state={'t_s': 30., 'omega': 1.}, feedback=DynamicConstraintFeedback(name='feedback'),
        telemetry=[{'must_not_load': 'telemetry'}])
    return PlanEvaluation(name='evaluation', schedule=schedule, feasible=True, science=science, twin=twin)


def mc(evaluation):
    return EnsembleResult(name='mc', schedule_hash=schedule_hash(evaluation.schedule),
        configuration={'science_requirements': [
            {'metric': name, 'relation': 'max', 'threshold': 1., 'unit': unit}
            for name, unit in [('sigma_xp_rad', 'rad'), ('sigma_yp_rad', 'rad'), ('sigma_ut1_s', 's')]]},
        summary={'estimator': 'stratified_monte_carlo', 'success_probability': .75,
            'metric_units': {'success_probability': '1'}, 'n_runs': 4, 'success_interval': [.2, .99],
            'inference': {'names': ['ut1_s', 'yp_rad', 'xp_rad'], 'bias': [1., 2., 3.],
                          'rmse': [4., 5., 6.], 'std': [.1, .2, .3], 'identifiable_probability_mass': .8,
                          'conditioning': 'Условно на исполнение/идентифицируемость',
                          'error_distributions': {'schema': 'eop-error-ecdf-1.0', 'content_fields': ['parameters'], 'parameters': {'must_not_load': [1]}}}},
        samples=[{'must_not_load': 'ensemble'}])


def events(evaluation):
    result = mc(evaluation)
    result.name = 'events'
    result.summary = {'schema': 'antenna-recovery-1.0', 'estimator': 'finite_weighted_event_scenarios',
        'mean_science_retention': 0., 'p05_science_retention': 0., 'worst_case_science_retention': 0.,
        'quality_pass_probability_confirmed': .6, 'quality_unknown_probability_mass': .1,
        'metric_units': {key: '1' for key in ['mean_science_retention', 'p05_science_retention',
                          'worst_case_science_retention', 'quality_pass_probability_confirmed']}}
    return result


def test_canonical_contract_units_scope_and_no_mutation():
    evaluation = fixture(); before = evaluation.to_dict()
    report = antenna_plan_report(evaluation, ensemble=mc(evaluation), recovery=events(evaluation))
    schema = json.loads(Path('src/mission_planner/scenarios/antenna/schemas/antennaarray-plan-result-1.0.schema.json').read_text())
    jsonschema.Draft202012Validator(schema).validate(report)
    assert report['feasibility']['ok']
    assert report['speed_metrics']['scans_total'] == 3
    assert report['speed_metrics']['scans_successful'] == 2
    assert report['speed_metrics']['baseline_observations_total'] == 5
    assert report['science_metrics']['formal_sigma_xp'] == pytest.approx(math.pi)
    assert report['metric_units']['science_metrics']['formal_sigma_xp'] == 'rad'
    assert report['science_metrics']['fisher_logdet_eop'] == -7.
    assert report['science_metrics']['sky_coverage_score'] == 2/48
    assert report['science_metrics']['mc_bias_xp'] == 3.
    assert report['science_metrics']['mc_rmse_ut1'] == 4.
    assert report['robustness_metrics']['robustness_mean'] == 0.
    assert report['robustness_metrics']['eop_quality_pass_probability'] == .75
    assert report['ensemble_summary']['eop_errors']['identifiable_probability_mass'] == .8
    assert report['metric_definitions']['fisher_parameter_scales'] == [1e-6, 2e-6, .001]
    assert report['decision_vector'] == evaluation.schedule.repaired_decisions
    assert evaluation.to_dict() == before
    assert json.loads(json.dumps(report, allow_nan=False)) == report


def test_unknown_is_not_zero_and_runtime_is_not_guessed_from_saved_objects():
    evaluation = fixture(); evaluation.science.metrics = {'successful_scans': 0}
    report = antenna_plan_report(evaluation)
    assert report['speed_metrics']['scans_successful'] == 0
    assert report['speed_metrics']['scans_total'] is None
    assert report['science_metrics']['formal_sigma_xp'] is None
    assert report['run_metadata']['l3_simulator_calls'] is None  # Наличие одного twin не даёт число попыток.
    assert report['run_metadata']['l4_synthetic_runs'] is None
    assert report['run_metadata']['planning_wall_time_s'] is None
    assert report['run_metadata']['project_revision'] is None
    assert report['feasibility']['repair_distance'] is None
    assert report['metric_provenance']['run_metadata.l3_simulator_calls']['reason']


@pytest.mark.parametrize('source', ['ensemble', 'recovery', 'dataset', 'twin'])
def test_mixing_different_schedule_versions_is_rejected(source):
    evaluation = fixture()
    if source == 'twin':
        evaluation.twin.schedule.actions[0].start_s += 1.
        options = {}
    else:
        value = (SyntheticDataset(name='data', scenario=evaluation.schedule.scenario.clone(), schedule_hash='different')
                 if source == 'dataset' else mc(evaluation))
        value.schedule_hash = 'different'; options = {source: value}
    with pytest.raises(PlannerError, match='REPORT_SOURCE_MISMATCH'):
        antenna_plan_report(evaluation, **options)


@pytest.mark.parametrize('raw,unit', [(True, 'rad'), (float('nan'), 'rad'), (1., None), (1., 'kg')])
def test_invalid_scalar_or_unit_never_becomes_a_science_number(raw, unit):
    evaluation = fixture(); evaluation.science.metrics['sigma_xp_rad'] = raw
    evaluation.science.metric_units['sigma_xp_rad'] = unit
    with pytest.raises(PlannerError):
        antenna_plan_report(evaluation)


def test_recovery_unknown_mass_and_physical_success_are_not_eop_probability():
    evaluation = fixture(); recovery = events(evaluation)
    report = antenna_plan_report(evaluation, recovery=recovery)
    assert report['robustness_metrics']['eop_quality_pass_probability'] is None
    assert report['recovery_summary']['quality_pass_probability_confirmed'] == .6
    recovery.summary['quality_unknown_probability_mass'] = 0.
    assert antenna_plan_report(evaluation, recovery=recovery)['robustness_metrics']['eop_quality_pass_probability'] == .6
    ensemble = mc(evaluation); ensemble.configuration['science_requirements'] = []
    assert antenna_plan_report(evaluation, ensemble=ensemble)['robustness_metrics']['eop_quality_pass_probability'] is None


def test_failed_and_stale_forecasts_keep_actual_state_without_false_confirmation():
    evaluation = fixture(); evaluation.twin.success = False
    report = antenna_plan_report(evaluation)
    assert not report['feasibility']['ok']
    assert report['simulator_summary']['final_state'] == {'t_s': 30., 'omega': 1.}
    assert 'PHYSICAL_EXECUTION_NOT_CONFIRMED' in report['feasibility']['reasons']
    evaluation.twin.success = True; evaluation.schedule.checked_hash = None
    assert not antenna_plan_report(evaluation)['feasibility']['ok']


def test_session_nodes_preserve_membership_and_do_not_double_count_unassigned_actions():
    evaluation = fixture(); schedule = evaluation.schedule
    first = schedule.actions[0].clone(); first.name = 'local1'; first.start_s = 0.
    second = schedule.actions[1].clone(); second.name = 'local2'; second.start_s = 0.
    root = PlanNode(name='mission', level='mission', children=[
        PlanNode(name='s1', level='session', actions=[first]),
        PlanNode(name='s2', level='session', offset_s=10., actions=[second])])
    schedule.blocks = [BlockPlacement(name='placed', node=root, start_s=0.,
        action_map={'s1/local1': 'a0', 's2/local2': 'a1'}, goal_map={'g0': 'g0', 'g1': 'g1'})]
    schedule.checked_hash = schedule_hash(schedule); evaluation.twin.schedule = schedule.clone()
    sessions = antenna_plan_report(evaluation)['schedule']['sessions']
    assert [s['scope'] for s in sessions] == ['declared_session', 'declared_session', 'actions_without_session_node']
    assert [[a['name'] for a in s['actions']] for s in sessions] == [['a0'], ['a1'], ['a2']]
    assert [s['start_s'] for s in sessions] == [0., 10., 20.]


def test_report_is_antenna_only_and_rejects_reversed_ensemble_roles():
    evaluation = fixture()
    with pytest.raises(PlannerError, match='REPORT_SOURCE_MISMATCH'):
        antenna_plan_report(evaluation, ensemble=events(evaluation))
    evaluation.schedule.scenario.scenario = 'spacecraft'
    with pytest.raises(PlannerError, match='REPORT_SCENARIO_MISMATCH'):
        antenna_plan_report(evaluation)


def test_restored_engine_provenance_is_json_and_old_rule_receipt_is_not_accepted():
    from mission_planner.domain import EngineSpec
    evaluation = fixture()
    evaluation.science.provenance['engine'] = EngineSpec(name='fixture-engine', kind='science',
        plugin_id='fisher', plugin_version='1', implementation_digest='a'*64)
    restored = PlanEvaluation.from_dict(evaluation.to_dict())
    report = antenna_plan_report(restored)
    assert json.loads(json.dumps(report))['synthetic_data_summary']['science_provenance']['engine']['plugin_id'] == 'fisher'
    # Совпадение hash не заменяет актуальный контракт проверки hard-формул.
    restored.schedule.scenario.config['constraints'] = [{'name': 'limit', 'kind': 'hard',
        'expression': {'kind': 'formula', 'source': 'start >= 0'},
        'approval_state': 'released', 'units': {'start': 's', 'duration': 's'}}]
    restored.schedule.checked_hash = schedule_hash(restored.schedule)
    restored.twin.schedule = restored.schedule.clone()
    report = antenna_plan_report(restored)
    assert report['feasibility']['current_checked_hash']
    assert not report['feasibility']['ok']
    assert report['feasibility']['confirmation_error']['code'] == 'PLAN_RECHECK_REQUIRED'


def test_all_31_required_metrics_match_the_vision_and_embedded_mc_keeps_provenance():
    import re
    vision = Path('docs/sources/project/20261008_наземная_антенная_сеть.md').read_text().split('24. **')[1].split('25. **')[0]
    required = set(re.findall(r'- `([^`]+)`', vision))
    evaluation = fixture(); ensemble = mc(evaluation)
    evaluation.robustness = ensemble.summary
    evaluation.schedule.scenario.config['robustness'] = {'configuration': ensemble.configuration}
    evaluation.schedule.checked_hash = schedule_hash(evaluation.schedule)
    evaluation.twin.schedule = evaluation.schedule.clone()
    report = antenna_plan_report(evaluation)
    paths = set(report['metric_provenance'])
    assert len(required) == 31
    assert required == {path.split('.')[1] for path in paths}
    assert report['run_metadata']['sources']['embedded_ensemble']
    assert report['science_metrics']['mc_bias_yp'] == 2.
    assert report['robustness_metrics']['eop_quality_pass_probability'] == .75


def test_msb_http_export_reads_no_payload_and_preserves_project(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from mission_planner.adapters.web.api import create_app
    from mission_planner.storage.payloads import externalize
    app = create_app(tmp_path, allow_insecure_lan=True, allowed_hosts=['testserver'])
    app.state.auth.create_user('operator', 'short-fixture-password', 'admin', bootstrap=True)
    store = app.state.store; project = store.create('reports')
    evaluation = fixture(); ensemble = mc(evaluation)
    for value in (evaluation, ensemble):
        project.add_item(externalize(value, store, project.name, threshold_bytes=1))
    store.save(project.name, project)
    def forbidden(*args, **kwargs):
        pytest.fail('Экспорт не должен загружать payload или запускать engine')
    monkeypatch.setattr(type(store), 'read_artifact', forbidden)
    from mission_planner.app.registry import EngineRegistry
    monkeypatch.setattr(EngineRegistry, 'resolve', forbidden)
    planner = MissionPlanner(project, artifact_store=store)
    before = project.fingerprint()
    report = planner.run_task(project.get_item('evaluation'), ensemble_name='mc', task='antenna_report')
    assert report['science_metrics']['mc_bias_xp'] == 3.
    assert project.fingerprint() == before
    assert any(ref['field'] == 'telemetry' for ref in report['artifact_refs'])
    assert any(ref['field'] == 'inference' for ref in report['artifact_refs'])
    with TestClient(app) as client:
        url = '/api/projects/reports/objects/evaluation/tasks/antenna_report?ensemble_name=mc'
        assert client.get(url).status_code == 401
        assert client.post('/api/session/login', json={'username': 'operator', 'password': 'short-fixture-password'}).status_code == 200
        response = client.get(url)
        assert response.status_code == 200, response.text
        assert response.headers['content-disposition'].endswith('result.json"')
        assert response.json() == report
    assert store.open('reports').fingerprint() == before
