"""Номинальный L4: реальное исполнение, стандартный pipeline и повторные серии."""

from planner import MissionPlanner
from planner.plugins.science_channels import read_channel_result
from tests.app.fixtures.antenna import demo_intent
from planner.storage.local_project_store import ProjectStore


CHANNELS = [{'channel_id': 'nominal-delay', 'observation': 'ariadna_nominal', 'science': 'workflow_science'}]


def test_nominal_channel_is_available_in_http_queue_and_saves_unknown_science(tmp_path):
    from fastapi.testclient import TestClient
    from aps_app.adapters.web.api import create_app
    from aps_app.jobs.job_manager import JobManager
    from aps_app.jobs.run_controller import execute_job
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
