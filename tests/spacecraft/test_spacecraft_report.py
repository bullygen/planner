"""Spacecraft §32: сохранённые сводки и read-only экспорт, без исполнения миссии."""

import json
from importlib.resources import files

import jsonschema
import pytest

from mission_planner.domain.plans import schedule_hash
from mission_planner.errors import PlannerError
from mission_planner.scenarios.spacecraft.spacecraft_report import spacecraft_plan_report
from scenarios.test_svlbi_report import fixture as segment_fixture
from scenarios.test_svlbi_report import ensemble


def fixture():
    """Буквальные значения с разными единицами, смешанная наука не суммируется."""
    result = segment_fixture()
    result.schedule.scenario.scenario = 'spacecraft'
    result.schedule.scenario.config = {'catalogue_ref': 'catalogue-version-3', 'sources': [{'source_id': 'q'}]}
    result.schedule.checked_hash = schedule_hash(result.schedule)
    result.twin.schedule = result.schedule.clone()
    result.twin.metrics.update(idle_time_s=2500., fuel_used_kg=500., minimum_propellant_reserve_margin_kg=4.)
    result.twin.metric_units.update(idle_time_s='ms', fuel_used_kg='g', minimum_propellant_reserve_margin_kg='kg')
    result.twin.final_state['resources']['propellant_kg'] = 24000.
    result.twin.telemetry_units['propellant_kg'] = 'g'
    result.science.provenance['schedule_hash'] = result.schedule.checked_hash
    result.science.metrics = {'scientific_value': 7.5, 'mandatory_completion_fraction': .5,
                             'too_completion_fraction': None, 'svlbi:session:image_nrmse': .2}
    result.science.metric_units = {key: '1' for key in result.science.metrics}
    result.science.fidelity = 'mixed_single_dish_and_visibility'
    result.objectives = {'configured_science': .42}
    result.objective_units = {'configured_science': '1'}
    return result


def schema():
    return json.loads(files('mission_planner.scenarios.spacecraft').joinpath('schemas/spacecraft-plan-result-1.0.schema.json').read_text())


def test_required_result_fields_use_exact_saved_sources_units_and_no_hidden_sum():
    value = fixture(); before = value.to_dict()
    result = spacecraft_plan_report(value, ensemble=ensemble(value))
    jsonschema.Draft202012Validator(schema()).validate(result)
    assert json.loads(json.dumps(result, allow_nan=False)) == result
    assert result['summary'] == {'science_value': 7.5, 'mandatory_completion_fraction': .5,
                                 'too_completion_fraction': None, 'idle_fraction': .25}
    assert result['metric_provenance']['summary.science_value']['source'] == 'science.metrics.scientific_value'
    assert result['metric_units']['summary.science_value'] == '1'
    assert result['metric_provenance']['summary.too_completion_fraction']['reason']
    assert result['science_summary']['metrics']['svlbi:session:image_nrmse'] == .2
    assert result['objectives'] == {'configured_science': .42}
    assert result['resources']['fuel'] == {'used_kg': .5, 'minimum_reserve_margin_kg': 4., 'final_propellant_kg': 24.}
    assert result['resources']['battery']['final_charge_ah'] == 2.
    assert result['run_metadata']['l4_fidelity'] == 'mixed_single_dish_and_visibility'
    assert result['catalogue_ref'] == 'catalogue-version-3'
    assert result['run_metadata']['catalogue']['status'] == 'declared'
    assert result['robustness']['source_ref'] == 'mc'
    assert result['bottlenecks'] == [] and result['bottlenecks_status'] == 'not_computed'
    assert 'must_not_load' not in json.dumps(result)
    assert value.to_dict() == before


def test_missing_values_and_recorded_zero_have_different_meanings():
    value = fixture()
    value.science.metrics['scientific_value'] = 0.
    assert spacecraft_plan_report(value)['summary']['science_value'] == 0.
    value.science = value.twin = None
    del value.schedule.scenario.config['catalogue_ref']
    result = spacecraft_plan_report(value)
    assert all(v is None for v in result['summary'].values())
    assert all(v is None for v in result['resources']['fuel'].values())
    assert not result['feasibility']['ok']
    assert result['catalogue_ref'] is None
    assert result['run_metadata']['catalogue']['inline_sources_path'] == ['scenario', 'config', 'sources']


@pytest.mark.parametrize('field,value,unit', [('idle_time_s', 11000., 'ms'), ('idle_time_s', -1., 's'),
    ('idle_time_s', 1., 'kg'), ('idle_time_s', True, 's'), ('idle_time_s', float('nan'), 's'),
    ('mandatory_completion_fraction', 1.1, '1'), ('scientific_value', -1., '1'), ('scientific_value', 1., None)])
def test_invalid_saved_measurement_is_not_published(field, value, unit):
    result = fixture()
    stage = result.twin if field == 'idle_time_s' else result.science
    stage.metrics[field] = value; stage.metric_units[field] = unit
    with pytest.raises(PlannerError):
        spacecraft_plan_report(result)


@pytest.mark.parametrize('stage', ['twin', 'science', 'ensemble'])
def test_sources_of_another_schedule_are_rejected(stage):
    result = fixture(); options = {}
    if stage == 'twin': result.twin.schedule.actions[0].start_s = 1.
    elif stage == 'science': result.science.provenance['schedule_hash'] = 'foreign'
    else:
        mc = ensemble(result); mc.schedule_hash = 'foreign'; options['ensemble'] = mc
    with pytest.raises(PlannerError, match='REPORT_SOURCE_MISMATCH'):
        spacecraft_plan_report(result, **options)


def test_public_task_http_and_payload_refs_do_not_read_arrays_or_run_engines(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from mission_planner.adapters.web.api import create_app
    from mission_planner.app.manipulator import MissionPlanner
    from mission_planner.app.registry import EngineRegistry
    from mission_planner.storage.payloads import externalize
    app = create_app(tmp_path, allow_insecure_lan=True, allowed_hosts=['testserver'])
    app.state.auth.create_user('operator', 'fixture-password', 'admin', bootstrap=True)
    store = app.state.store; project = store.create('reports')
    evaluation = fixture()
    for obj in (evaluation, ensemble(evaluation)):
        project.add_item(externalize(obj, store, project.name, threshold_bytes=1))
    store.save(project.name, project)
    def forbidden(*args, **kwargs): pytest.fail('Экспорт не должен читать blobs или исполнять движки')
    monkeypatch.setattr(type(store), 'read_artifact', forbidden)
    monkeypatch.setattr(EngineRegistry, 'resolve', forbidden)
    planner = MissionPlanner(project, artifact_store=store)
    before = project.fingerprint()
    result = planner.run_task(project.get_item('evaluation'), task='spacecraft_report', ensemble_name='mc')
    assert project.fingerprint() == before
    assert {'telemetry', 'resource_profiles', 'inference', 'samples'} <= {r['field'] for r in result['artifact_refs']}
    with TestClient(app) as client:
        url = '/api/projects/reports/objects/evaluation/tasks/spacecraft_report?ensemble_name=mc'
        assert client.get(url).status_code == 401
        assert client.post('/api/session/login', json={'username': 'operator', 'password': 'fixture-password'}).status_code == 200
        response = client.get(url)
        assert response.status_code == 200, response.text
        assert response.json() == result
        assert response.headers['content-disposition'].endswith('result.json"')
        fragment = client.get('/api/extensions/spacecraft/spacecraft-plan-details.html')
        assert fragment.status_code == 200 and 'id="spacecraft-report-export"' in fragment.text
    jsonschema.Draft202012Validator(schema()).validate(result)
    assert store.open(project.name).fingerprint() == before


def test_configuration_help_and_wrong_arguments_remain_scenario_specific():
    from mission_planner.domain.configuration_help import configuration_help
    from mission_planner.scenarios.spacecraft.spacecraft_report_task import SpacecraftReport
    rows = [row for row in configuration_help()['entries'] if row['owner'] == 'task:spacecraft_report']
    assert len(rows) == 1 and rows[0]['scenarios'] == ['spacecraft']
    for attributes in ({'extra': 1}, {'ensemble_name': ''}, {'ensemble_name': 1}):
        with pytest.raises(PlannerError, match='REPORT_ARGUMENT_INVALID'):
            SpacecraftReport(None).run_planevaluation(fixture(), attributes)
    value = fixture(); value.schedule.scenario.scenario = 'svlbi'
    with pytest.raises(PlannerError, match='REPORT_SCENARIO_MISMATCH'):
        spacecraft_plan_report(value)
