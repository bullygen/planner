"""Training §52: готовые metrics/evidence, без optimizer, inference и физических runs."""

from copy import deepcopy
from types import SimpleNamespace as NS

import pytest

from mission_planner.domain import BenchmarkRun, DatasetManifest
from mission_planner.plugins.training.core.storage import by_role, publish_json, read_json
from mission_planner.plugins.training.graph_transformer.evaluation.benchmark_evidence import publish_summary
from mission_planner.plugins.training.graph_transformer.workflow.results import (
    begin_training_context,
    training_hardware,
    training_result,
    validate_training_result,
)
from mission_planner.storage.local_project_store import digest
from training.graph_transformer.evaluation.benchmark_fixtures import register_with_literal_benchmark
from training.graph_transformer.model.test_model_contract import registry_fixture


@pytest.fixture
def result_fixture(registry_fixture, monkeypatch):
    from mission_planner.app import provenance
    planner, make_run = registry_fixture
    run = make_run()
    contract = read_json(planner, by_role(run, 'model-contract'))
    versions = contract['versions']
    monkeypatch.setattr(provenance, 'software_manifest', lambda **kwargs: versions)
    from mission_planner.plugins.training.graph_transformer.evaluation import approval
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
        from training.graph_transformer.evaluation.benchmark_fixtures import admission_evidence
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


def test_canonical_report_uses_selected_epoch_and_marks_unmeasured_splits(result_fixture, monkeypatch):
    planner, run, _ = result_fixture
    before = run.to_dict()
    original = planner.artifact_store.read_artifact
    def read(project, ref):
        assert ref.role in {'model-contract', 'dataset-manifest'}, 'No tensor/history payload should be loaded'
        return original(project, ref)
    monkeypatch.setattr(planner.artifact_store, 'read_artifact', read)
    report = validate_training_result(training_result(planner, run))
    assert report['metrics']['train']['selected_checkpoint']['values'] == {'loss': 1., 'label_counts': {'policy': 1}}
    assert report['metrics']['validation']['selected_checkpoint']['values'] == {'loss': 1.1}
    assert report['metrics']['train']['epochs_recorded'] == 3
    assert report['metrics']['test'] == {'status': 'not_recorded', 'benchmarks': {}}
    assert report['metrics']['ood_test'] == {'status': 'not_recorded', 'benchmarks': {}}
    assert report['promotion_recommendation'] == 'MANUAL_REVIEW'
    assert report['run_metadata']['code_commit'] is None
    assert report['run_metadata']['availability']['code_commit'] == 'not_recorded'
    assert {ref['role'] for ref in report['checkpoints']} == {'model-weights', 'training-resume'}
    assert report['pipeline_id'] == run.provenance['training_result_context']['pipeline_id']
    assert run.to_dict() == before


@pytest.mark.parametrize('case,expected', [('both', 'VALIDATED'), ('one', 'MANUAL_REVIEW'),
    ('failed', 'REJECTED'), ('old', 'MANUAL_REVIEW'), ('unavailable', 'MANUAL_REVIEW')])
def test_recommendations_require_saved_current_evidence_for_each_role(result_fixture, monkeypatch, case, expected):
    planner, run, benchmark = result_fixture
    chosen = [benchmark('l2')]
    if case != 'one':
        chosen.append(benchmark('l1', passed=case != 'failed', fresh=case != 'old', summary=case != 'unavailable'))
    original = planner.artifact_store.read_artifact
    def read(project, ref):
        assert ref.role != 'fixture-benchmark-results', 'Full benchmark JSON must not be loaded'
        return original(project, ref)
    monkeypatch.setattr(planner.artifact_store, 'read_artifact', read)
    before = planner.project.to_dict()
    result = training_result(planner, run, benchmarks=chosen)
    assert result['promotion_recommendation'] == expected
    assert result['metrics']['test']['benchmarks']['l2']['test_instances'] == 2
    assert result['metrics']['ood_test']['benchmarks']['l2']['ood_instances'] == 1
    assert planner.project.to_dict() == before
    assert bool(result['recommendation_reasons']) == (expected != 'VALIDATED')


@pytest.mark.parametrize('damage,code', [('weights', 'BENCHMARK_MODEL_MISMATCH'), ('dataset', 'BENCHMARK_MODEL_MISMATCH'),
    ('metrics', 'BENCHMARK_EVIDENCE_MISMATCH'), ('file', 'ARTIFACT_CORRUPTED'), ('duplicate', 'BENCHMARK_ROLE_DUPLICATE')])
def test_wrong_or_corrupted_benchmark_cannot_support_recommendation(result_fixture, damage, code):
    planner, run, benchmark = result_fixture
    item = benchmark('l2')
    if damage == 'weights': item.model_hash = '0'*64
    elif damage == 'dataset': item.dataset_hash = '0'*64
    elif damage == 'metrics': item.metrics['passed'] = False
    elif damage == 'file':
        ref = by_role(item, 'fixture-benchmark-results')
        (planner.artifact_store.project_path(planner.project.name) / ref.relative_path).write_bytes(b'x'*ref.size_bytes)
    with pytest.raises(Exception, match=code):
        training_result(planner, run, benchmarks=[item, item] if damage == 'duplicate' else [item])


def test_report_task_is_msb_data_product_and_survives_project_transfer(result_fixture, tmp_path):
    planner, run, benchmark = result_fixture
    names = [benchmark(role).name for role in ('l1', 'l2')]
    original = run.to_dict()
    result = planner.run_task(run, task='training_result', benchmarks=names)
    assert result.format_id == 'planner-training-run-result-1.0'
    assert read_json(planner, result.artifacts['report']) == result.data
    assert result.data['promotion_recommendation'] == 'VALIDATED'
    assert planner.journal.entries[-1]['operation'] == 'run_task'
    assert planner.journal.entries[-1]['attributes']['task'] == 'training_result'
    assert run.to_dict() == original
    assert planner.run_task(run, task='training_result', benchmarks=names).to_dict() == result.to_dict()
    catalogue = planner.get_catalogue()
    assert catalogue['tasks']['training_result']['inputs'] == ['trainingrun']
    assert catalogue['tasks']['training_result']['read_only'] is False
    assert 'training_result' not in catalogue['operations']
    store = planner.artifact_store
    store.save(planner.project.name, planner.project)
    archive = store.export_bundle(planner.project.name, tmp_path / 'bundle.tar.gz')
    copied = store.import_bundle('copied', archive)
    assert copied.get_item(result.name).to_dict() == result.to_dict()
    assert read_json(NS(artifact_store=store, project=copied), result.artifacts['report']) == result.data


def test_train_operation_publishes_result_without_registration_or_promotion(result_fixture, monkeypatch):
    from mission_planner.plugins.training.graph_transformer.learning import trainer as learning
    planner, run, _ = result_fixture
    monkeypatch.setattr(learning, 'train_model', lambda *args: run.clone())
    dataset = DatasetManifest(name='fixture-dataset', manifest=run.dataset_manifest, artifacts=[by_role(run, 'dataset-manifest')])
    result = planner.train(dataset, configuration=run.config)
    report = read_json(planner, by_role(result, 'training-result'))
    assert report['training_run_id'] == read_json(planner, by_role(run, 'model-contract'))['training_run_id']
    assert report['promotion_recommendation'] == 'MANUAL_REVIEW'
    assert not any(type(item).__name__ == 'ModelRegistryEntry' for item in planner.project.get_items())


def test_archived_unknown_runtime_is_not_replaced_with_exporter_hardware(result_fixture):
    planner, run, _ = result_fixture
    run.provenance = {}
    report = training_result(planner, run)
    assert report['pipeline_id'] is None
    assert report['run_metadata']['hardware'] == {}
    assert report['run_metadata']['started_at'] is report['run_metadata']['finished_at'] is None


def test_resume_metadata_preserves_first_start_and_records_each_device(result_fixture, tmp_path):
    planner, run, _ = result_fixture
    previous = run.provenance['training_result_context']
    before = deepcopy(previous)
    versions = read_json(planner, by_role(run, 'model-contract'))['versions']
    value = begin_training_context(planner, NS(name='fixture-dataset'), run.config, versions,
                                   {'device': 'another_fixture'}, previous=previous, resumed=True)
    assert value['run_metadata']['started_at'] == previous['run_metadata']['started_at']
    assert value['run_metadata']['finished_at'] is None
    assert len(value['run_metadata']['hardware']['attempts']) == 2
    assert value['pipeline_id'] == previous['pipeline_id']
    assert previous == before
    unknown = begin_training_context(planner, NS(name='fixture-dataset'), run.config, versions, {}, resumed=True)
    assert unknown['run_metadata']['started_at'] is None
    # Реальный формат безопасного checkpoint; один tensor, без optimizer/train.
    import torch

    from mission_planner.plugins.training.graph_transformer.learning.checkpoints import atomic_checkpoint
    path = tmp_path / 'metadata-checkpoint.pt'
    atomic_checkpoint(path, {'training_result_context': value, 'model': {'fixture': torch.tensor([0.])}})
    assert torch.load(path, map_location='cpu', weights_only=True)['training_result_context'] == value


def test_cpu_hardware_capture_does_not_probe_cuda():
    class NoCuda:
        def __getattr__(self, name):
            pytest.fail('CPU metadata must not initialize CUDA')
    value = training_hardware(NS(__version__='fixture', get_num_threads=lambda: 1, cuda=NoCuda()), 'cpu')
    assert value['device'] == 'cpu' and value['torch_cpu_threads'] == 1 and 'cuda' not in value


def test_cuda_hardware_metadata_uses_selected_device_only():
    calls = []
    def properties(index):
        calls.append(index)
        return NS(name='fixture GPU', total_memory=123, major=8, minor=0)
    torch = NS(__version__='fixture', get_num_threads=lambda: 2,
               cuda=NS(current_device=lambda: 3, get_device_properties=properties))
    value = training_hardware(torch, 'cuda')
    assert calls == [3]
    assert value['cuda'] == {'index': 3, 'name': 'fixture GPU', 'total_memory_bytes': 123, 'compute_capability': [8, 0]}


def test_http_report_request_runs_existing_task_without_model_state_change(result_fixture, monkeypatch):
    from fastapi.testclient import TestClient

    from mission_planner.adapters.web.api import create_app
    from mission_planner.app import run_controller
    from mission_planner.app.job_manager import JobManager
    planner, run, benchmark = result_fixture
    names = [benchmark(role).name for role in ('l1', 'l2')]
    entry = register_with_literal_benchmark(planner, run)
    original = entry.to_dict()
    store = planner.artifact_store
    store.save(planner.project.name, planner.project)
    versions = read_json(planner, by_role(run, 'model-contract'))['versions']
    monkeypatch.setattr(run_controller, 'software_manifest', lambda **kwargs: versions)
    monkeypatch.setattr('mission_planner.app.provenance.software_manifest', run_controller.software_manifest)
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


@pytest.mark.parametrize('field', ['schema_version', 'training_run_id', 'project_id', 'pipeline_id', 'dataset_id',
    'model_contract', 'training_config', 'checkpoints', 'metrics', 'benchmark', 'simulator_provenance',
    'artifacts', 'run_metadata', 'promotion_recommendation'])
def test_result_requires_every_specification_field(result_fixture, field):
    planner, run, _ = result_fixture
    value = training_result(planner, run)
    del value[field]
    with pytest.raises(Exception, match='TRAINING_RESULT_INVALID'):
        validate_training_result(value)


@pytest.mark.parametrize('change', ['id', 'seed', 'commit', 'weights', 'date', 'order', 'recommendation', 'nonfinite'])
def test_inconsistent_report_is_rejected(result_fixture, change):
    planner, run, _ = result_fixture
    value = deepcopy(training_result(planner, run))
    if change == 'id': value['dataset_id'] = '0'*64
    elif change == 'seed': value['run_metadata']['seeds'] = [999]
    elif change == 'commit': value['run_metadata']['code_commit'] = 'f'*40
    elif change == 'weights': value['artifacts']['model-weights']['sha256'] = '0'*64
    elif change == 'date': value['run_metadata']['started_at'] = '2026-02-30T00:00:00Z'
    elif change == 'order': value['run_metadata']['finished_at'] = '2025-01-01T00:00:00Z'
    elif change == 'recommendation': value['promotion_recommendation'] = 'VALIDATED'
    else: value['training_summary']['wall_s'] = float('nan')
    with pytest.raises(Exception, match='TRAINING_RESULT_INVALID'):
        validate_training_result(value)
