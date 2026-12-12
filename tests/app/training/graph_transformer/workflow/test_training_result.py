"""Training §52: готовые metrics/evidence, без optimizer, inference и физических runs."""

from planner.plugins.training.core.storage import by_role, read_json

from tests.fixtures.benchmark import register_with_literal_benchmark


def test_http_report_request_runs_existing_task_without_model_state_change(result_fixture, monkeypatch):
    from fastapi.testclient import TestClient

    from aps_app.adapters.web.api import create_app
    from aps_app.jobs import run_controller
    from aps_app.jobs.job_manager import JobManager
    planner, run, benchmark = result_fixture
    names = [benchmark(role).name for role in ('l1', 'l2')]
    entry = register_with_literal_benchmark(planner, run)
    original = entry.to_dict()
    store = planner.artifact_store
    store.save(planner.project.name, planner.project)
    versions = read_json(planner, by_role(run, 'model-contract'))['versions']
    monkeypatch.setattr(run_controller, 'software_manifest', lambda **kwargs: versions)
    monkeypatch.setattr('planner.runtime.provenance.software_manifest', run_controller.software_manifest)
    app = create_app(store.root, allow_insecure_lan=True, allowed_hosts=['testserver'])
    app.state.auth.create_user('fixture', 'test-password-with-length', 'admin', bootstrap=True)
    with TestClient(app) as client:
        login = client.post('/api/session/login', json={'username': 'fixture', 'password': 'test-password-with-length'})
        client.headers['x-csrf-token'] = login.json()['csrf_token']
        catalogue = client.get('/api/catalogue').json()
        assert catalogue['tasks']['training_result']['inputs'] == ['trainingrun']
        assert any(row['owner'] == 'task:training_result' and row['path'] == ['benchmarks']
                   for row in catalogue['configuration_help']['entries'])
        response = client.post('/api/projects/' + planner.project.name + '/operations/run_task', json={
            'object_name': run.name, 'fingerprint': planner.project.fingerprint(),
            'attributes': {'task': 'training_result', 'benchmarks': names}})
        assert response.status_code == 200, response.text
        job = response.json()['job']
        jobs = JobManager(store)
        claim = jobs.claim(kind='worker', job_id=job['id'])
        run_controller.execute_job(store.root, job['id'], claim['token'])
        finished = jobs.get(job['id'])
        assert finished['status'] == 'COMPLETE', finished
        exported = client.get('/api/projects/' + planner.project.name + '/objects/' + finished['result_name']).json()
        assert exported['data']['promotion_recommendation'] == 'VALIDATED'
        assert store.open(planner.project.name).get_item(entry.name).to_dict() == original
