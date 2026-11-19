"""Training §52: готовые metrics/evidence, без optimizer, inference и физических runs."""
from types import SimpleNamespace as NS

import pytest

from planner.domain import BenchmarkRun
from planner.plugins.training.core.storage import by_role, publish_json, read_json
from planner.plugins.training.graph_transformer.evaluation.benchmark_evidence import publish_summary

from planner.plugins.training.graph_transformer.workflow.results import begin_training_context, training_result
from tests.app.training.graph_transformer.evaluation.benchmark_fixtures import register_with_literal_benchmark
from tests.app.training.graph_transformer.model.test_model_contract import registry_fixture


@pytest.fixture
def result_fixture(registry_fixture, monkeypatch):
    from planner.runtime import provenance
    planner, make_run = registry_fixture
    run = make_run()
    contract = read_json(planner, by_role(run, 'model-contract'))
    versions = contract['versions']
    monkeypatch.setattr(provenance, 'software_manifest', lambda **kwargs: versions)
    from planner.plugins.training.graph_transformer.evaluation import approval
    monkeypatch.setattr(approval, 'software_manifest', lambda **kwargs: versions)
    run.metrics = {'history': [
        {'stage': 'gds_imitation_pretrain', 'epoch': epoch, 'train': {'loss': loss, 'label_counts': {'policy': 1} if epoch else {}}, 'validation': {'loss': loss + .1}}
        for epoch, loss in [(0, 2.), (1, 1.), (2, 3.)]],
        'parameters': contract['parameter_count'], 'wall_s': 0.5, 'best': {'gds_imitation_pretrain': {'epoch': 1, 'loss': 1.1}}}
    resume = planner.artifact_store.put_artifact(planner.project.name, b'opaque resume fixture', role='training-resume')
    run.artifacts += [resume, publish_json(planner, 'training-metrics', run.metrics)]
    context = begin_training_context(planner, NS(name='fixture-dataset'), run.config, versions, {'device': 'fixture_cpu'})
    context['run_metadata']['started_at'] = '2026-01-01T00:00:00Z'
    context['run_metadata']['finished_at'] = '2026-01-01T00:00:01Z'
    run.provenance = {'training_result_context': context}
    planner.project.add_item(run)
    run = planner.project.get_item(run.name)
    def benchmark(role, *, passed=True, fresh=True, summary=True):
        from tests.app.training.graph_transformer.evaluation.benchmark_fixtures import admission_evidence
        evidence = admission_evidence(role, model_hash=contract['weights_sha256'],
            dataset_hash=contract['training_dataset_id'], versions=versions if fresh else {'older': True}, passed=passed)
        metrics = evidence['metrics']
        reference = publish_json(planner, 'fixture-benchmark-results', evidence)
        references = [reference] + ([publish_summary(planner, evidence, reference)] if summary else [])
        value = BenchmarkRun(name='benchmark-' + role, metrics=metrics, configuration=evidence['configuration'],
            model_hash=evidence['model_hash'], dataset_hash=evidence['dataset_hash'], artifacts=references,
            records=[{'must_not_load': True}], provenance={'results_ref': reference.to_dict()})
        planner.project.add_item(value)
        return planner.project.get_item(value.name)
    return planner, run, benchmark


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
