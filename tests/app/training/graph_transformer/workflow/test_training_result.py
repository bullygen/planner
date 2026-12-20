"""Training §52: готовые metrics/evidence, без optimizer, inference и физических runs."""

import pytest

from planner.plugins.training.core.storage import by_role, read_json

from tests.fixtures.benchmark import admission_evidence, register_with_literal_benchmark, save_benchmark


@pytest.mark.parametrize('expected', ['VALIDATED', 'REJECTED'])
def test_http_report_request_runs_existing_task_without_model_state_change(result_fixture, monkeypatch, expected):
    from fastapi.testclient import TestClient

    from aps_app.adapters.web.api import create_app
    from aps_app.jobs import run_controller
    from aps_app.jobs.job_manager import JobManager
    planner, run, benchmark = result_fixture
    contract = read_json(planner, by_role(run, 'model-contract'))
    versions = contract['versions']
    names = [benchmark('l1').name]
    if expected == 'REJECTED':
        failed = admission_evidence(model_hash=contract['weights_sha256'], dataset_hash=contract['training_dataset_id'],
                                    versions=versions, passed=False)
        for method, calls in (('gds', 10), ('learned', 13)):
            failed['records'][0][method]['full_native_calls'] = calls
            failed['metrics']['algorithms'][method]['full_native_calls'] = calls
            failed['metrics']['native_calls'][method] = calls
        result = save_benchmark(planner, failed, name='failed-l2')
        planner.project.add_item(result)
        names.append(result.name)
    else:
        names.append(benchmark('l2').name)
    entry = register_with_literal_benchmark(planner, run)
    original = entry.to_dict()
    store = planner.artifact_store
    store.save(planner.project.name, planner.project)
    monkeypatch.setattr(run_controller, 'software_manifest', lambda **kwargs: versions)
    monkeypatch.setattr('planner.runtime.provenance.software_manifest', run_controller.software_manifest)
    app = create_app(store.root, allow_insecure_lan=True, allowed_hosts=['testserver'])
    app.state.auth.create_user('fixture', 'test-password-with-length', 'admin', bootstrap=True)
    with TestClient(app) as client:
        login = client.post('/api/session/login', json={'username': 'fixture', 'password': 'test-password-with-length'})
        client.headers['x-csrf-token'] = login.json()['csrf_token']
        catalogue = client.get('/api/catalogue').json()
        assert catalogue['public_operations']['training_result']['input_types'] == ['TrainingRun']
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
        assert exported['data']['promotion_recommendation'] == expected
        if expected == 'REJECTED':
            metrics = exported['data']['benchmark']['results']['l2']['metrics']
            assert metrics['passed'] is False
            calls = metrics['native_calls']
            assert calls['gds'] - calls['learned'] == -3
        assert store.open(planner.project.name).get_item(entry.name).to_dict() == original
