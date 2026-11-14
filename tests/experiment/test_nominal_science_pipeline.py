"""Номинальный L4: реальное исполнение, стандартный pipeline и повторные серии."""

import pytest

from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import MissionProject, SyntheticDataset
from mission_planner.errors import PlannerError
from mission_planner.plugins.science.workflow import WorkflowScienceEngine
from mission_planner.plugins.science_channels import read_channel_result
from mission_planner.scenarios.antenna.antennaarray import demo_intent
from mission_planner.storage.local_project_store import ProjectStore


CHANNELS = [{'channel_id': 'nominal-delay', 'observation': 'ariadna_nominal', 'science': 'workflow_science'}]


def test_evaluate_passes_through_nominal_ariadna_without_delay_calculation(monkeypatch):
    from mission_planner.plugins.science.astrometry import ariadna
    monkeypatch.setattr(ariadna, 'compute_polynomials', lambda **kw: pytest.fail('Nominal API must not calculate delays'))
    intent = demo_intent(scan_count=1)
    intent.scenario.profile.observation, intent.scenario.profile.science = 'ariadna_nominal', 'workflow_science'
    project = MissionProject(name='nominal-science')
    project.add_item(intent)
    planner = MissionPlanner(project)
    original = intent.to_dict()
    result = planner.evaluate(intent)
    assert result.feasible and result.twin.success
    assert result.science.fidelity == 'workflow_placeholder'
    assert result.science.metrics == {'processed_records': 1}
    assert result.science.inference == {'status': 'NOT_AVAILABLE', 'workflow_status': 'COMPLETE',
        'scientific_values': None, 'reason': 'scientific_content_not_implemented'}
    assert result.science.provenance['nominal_api'] == 'ariadna'
    assert result.science.provenance['external_model_called'] is False
    assert intent.to_dict() == original


def test_common_system_pipeline_repeats_channels_and_reopens_without_extra_l3(tmp_path, monkeypatch):
    from experiment.coordinated_cases import coordinated_system
    base, system = coordinated_system()
    store = ProjectStore(tmp_path)
    store.create(base.project.name)
    store.save(base.project.name, base.project)
    planner = MissionPlanner(store.open(base.project.name), artifact_store=store)
    run = planner.pipeline({
        'execution': {'operation': 'run_task', 'obj': planner.project.get_item(system.name),
                      'task': 'evaluate_experiment_system', 'repair_limit': 0},
        'analysis': {'operation': 'run_task', 'obj': '@execution', 'task': 'analyze_execution_channels',
                     'channels': CHANNELS, 'seed': 7},
    })
    saved = planner.materialize(run.output)
    report = read_channel_result(saved)
    assert report['workflow_status'] == 'COMPLETE' and report['status'] == 'UNKNOWN'
    row = report['channels'][0]
    assert row['status'] == 'NOT_AVAILABLE' and row['workflow_placeholder'] is True
    assert row['metrics'] == {'processed_records': 2}
    assert row['l4_synthetic_runs'] == 1
    source = planner.project.get_item(report['source_execution_name'])
    before = source.to_dict()
    monkeypatch.setattr(planner, 'simulate', lambda *a, **k: pytest.fail('Repeated analysis must reuse saved L3'))
    series = []
    for seed in (7, 8, 7):
        value = planner.run_task(source, task='analyze_execution_channels', channels=CHANNELS, seed=seed)
        series.append(planner.materialize(value))
    assert series[0].to_dict() == series[2].to_dict() == saved.to_dict()
    assert series[1].data['seed'] == 8 and series[1].name != series[0].name
    assert source.to_dict() == before
    store.save(planner.project.name, planner.project)
    reopened = MissionPlanner(store.open(planner.project.name), artifact_store=store)
    assert read_channel_result(reopened.materialize(reopened.project.get_item(saved.name))) == report


def test_placeholder_processor_does_not_accept_unmarked_scientific_data():
    scene = demo_intent(scan_count=1).scenario
    data = SyntheticDataset(name='unmarked', scenario=scene, schedule_hash='input')
    with pytest.raises(PlannerError, match='WORKFLOW_DATA_REQUIRED'):
        WorkflowScienceEngine(scenarios=('antennaarray',)).infer(data)


def test_nominal_channel_is_available_in_http_queue_and_saves_unknown_science(tmp_path):
    from fastapi.testclient import TestClient
    from mission_planner.adapters.web.api import create_app
    from mission_planner.app.job_manager import JobManager
    from mission_planner.app.run_controller import execute_job
    store = ProjectStore(tmp_path)
    project = store.create('nominal-http')
    intent = demo_intent(scan_count=1)
    project.add_item(intent)
    planner = MissionPlanner(project, artifact_store=store)
    evaluation = planner.evaluate(intent)
    store.save(project.name, project)
    app = create_app(tmp_path, allow_insecure_lan=True, allowed_hosts=['testserver'])
    app.state.auth.create_user('operator', 'nominal-workflow-password', 'planner', bootstrap=True)
    with TestClient(app, base_url='https://testserver') as client:
        login = client.post('/api/session/login', json={'username': 'operator', 'password': 'nominal-workflow-password'})
        client.headers['x-csrf-token'] = login.json()['csrf_token']
        engines = client.get('/api/catalogue').json()['engines']
        entry = next(row for row in engines if row['plugin_id'] == 'ariadna_nominal')
        assert entry['capabilities']['workflow_placeholder'] is True
        response = client.post('/api/projects/nominal-http/operations/run_task', json={
            'object_name': evaluation.name, 'fingerprint': project.fingerprint(),
            'attributes': {'task': 'analyze_execution_channels', 'channels': CHANNELS, 'seed': 7}})
        assert response.status_code == 200, response.text
        job = response.json()['job']
    jobs = JobManager(store)
    claim = jobs.claim(kind='worker', job_id=job['id'])
    assert claim is not None
    execute_job(store.root, job['id'], claim['token'])
    completed = jobs.get(job['id'])
    assert completed['status'] == 'COMPLETE', completed['error']
    reopened = MissionPlanner(store.open(project.name), artifact_store=store)
    report = read_channel_result(reopened.materialize(reopened.project.get_item(completed['result_name'])))
    assert report['workflow_status'] == 'COMPLETE' and report['status'] == 'UNKNOWN'
    assert report['channels'][0]['workflow_placeholder'] is True
    assert reopened.project.get_item(evaluation.name).science is None
