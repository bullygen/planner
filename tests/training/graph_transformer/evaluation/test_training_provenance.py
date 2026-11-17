"""Training §34: настоящая MSB маршрутизация, trainer заменён выдачей fixture.

Ни датасет, ни веса не генерируются обучением. Файлы содержат только малые
метаданные/opaque bytes; проверяется происхождение результата и переносимость.
"""

import json

import pytest

from mission_planner.domain import DatasetManifest
from mission_planner.plugins.training.core.storage import by_role, read_json
from training.graph_transformer.evaluation.benchmark_fixtures import register_with_literal_benchmark
from training.graph_transformer.model.test_model_contract import registry_fixture


@pytest.fixture
def recorded_training(registry_fixture, monkeypatch):
    """MSB вызывает тот же Train handler, но не optimizer или научные модели."""
    from mission_planner.plugins.training.graph_transformer.learning import trainer as learning
    planner, make_run = registry_fixture
    run = make_run()
    dataset = DatasetManifest(name='fixture-dataset', manifest=run.dataset_manifest,
                              artifacts=[by_role(run, 'dataset-manifest')])
    planner.project.add_item(dataset)
    monkeypatch.setattr(learning, 'train_model', lambda *args: run.clone())
    return planner, planner.project.get_item(dataset.name), run


def test_python_session_journal_is_linked_without_invented_worker_manifest(recorded_training):
    planner, dataset, template = recorded_training
    result = planner.train(dataset, configuration=template.config)
    entry = register_with_literal_benchmark(planner, result)
    evidence = read_json(planner, by_role(entry, 'model-training-evidence'))
    assert evidence['status'] == 'recorded' and evidence['source'] == 'python_session'
    assert evidence['training_result_fingerprint'] == result.fingerprint()
    journal = read_json(planner, evidence['journal_ref'])
    assert evidence['omitted_run_metadata'] == ['seconds']
    assert all('seconds' not in row for row in journal)
    assert any('seconds' in row for row in planner.journal.entries)
    assert len(evidence['request_indices']) == 1
    request = journal[evidence['request_indices'][0]]
    assert request['operation'] == 'train' and request['status'] is True
    assert request['attributes']['configuration'] == result.config
    assert 'register_model' not in [item['operation'] for item in journal]
    assert 'runs' not in evidence
    repeated = register_with_literal_benchmark(planner, result)
    assert repeated.to_dict() == entry.to_dict()


def test_resolved_optimizer_defaults_preserve_original_python_request(recorded_training):
    from copy import deepcopy

    from mission_planner.plugins.training.graph_transformer.evaluation.provenance import registration_evidence
    from mission_planner.plugins.training.graph_transformer.learning.optimization import (
        optimization_configuration,
    )
    from fixtures.training import smoke_training_configuration
    planner, dataset, template = recorded_training
    requested = smoke_training_configuration()
    for key in ('batch_size', 'optimizer', 'loss_weights'):
        requested.pop(key)
    planner.train(dataset, configuration=requested)  # Trainer fixture, без вычисления.
    saved = template.clone()
    heads = sorted(saved.dataset_manifest['target_normalization'])
    saved.config = optimization_configuration(requested, heads)
    evidence = registration_evidence(planner, saved, versions={})
    assert evidence['status'] == 'recorded' and evidence['source'] == 'python_session'
    journal = read_json(planner, evidence['journal_ref'])
    assert journal[evidence['request_indices'][0]]['attributes']['configuration'] == requested
    changed = deepcopy(saved.config); changed['batch_size'] = 2
    saved.config = changed
    assert registration_evidence(planner, saved, versions={})['status'] == 'unavailable'


@pytest.mark.parametrize('optimizer', [{'name': 'adamw', 'betas': [.8, .95]},
                                     {'name': 'sgd', 'momentum': .9, 'nesterov': True}])
def test_editable_optimizer_configuration_survives_msb_save_and_bundle(recorded_training, monkeypatch, tmp_path, optimizer):
    from mission_planner.plugins.training.core.storage import publish_json
    from mission_planner.plugins.training.graph_transformer.learning import trainer as learning
    from mission_planner.plugins.training.graph_transformer.learning.optimization import (
        optimization_configuration,
    )
    from fixtures.training import smoke_training_configuration
    from mission_planner.storage.local_project_store import digest
    planner, dataset, template = recorded_training
    requested = {**smoke_training_configuration(), 'batch_size': 3, 'optimizer': optimizer,
                 'loss_weights': {'policy': .5, 'outcome': {'fixture_metric': 0.}, 'ranking': {'fixture_metric': 2.}}}
    expected = optimization_configuration(requested, ['fixture_metric'])
    def train(_, source, configuration):
        assert source.manifest == dataset.manifest
        result = template.clone()
        result.config = optimization_configuration(configuration, ['fixture_metric'])
        contract = read_json(planner, by_role(result, 'model-contract'))
        contract['training_run_id'] = digest({'configuration': result.config,
            'dataset': result.dataset_manifest['dataset_id'], 'versions': contract['versions']})
        result.artifacts = [ref for ref in result.artifacts if ref.role != 'model-contract'] + [
            publish_json(planner, 'model-contract', contract)]
        return result
    monkeypatch.setattr(learning, 'train_model', train)
    result = planner.train(dataset, configuration=requested)
    assert result.config == expected
    store = planner.artifact_store
    store.save(planner.project.name, planner.project)
    assert store.open(planner.project.name).get_item(result.name).config == expected
    bundle = store.export_bundle(planner.project.name, tmp_path/'settings.tar.gz')
    assert store.import_bundle('copied', bundle).get_item(result.name).config == expected


@pytest.mark.parametrize('change', ['unrecorded', 'configuration', 'dataset'])
def test_unmatched_imported_training_run_has_explicit_unavailable_evidence(recorded_training, change):
    from mission_planner.plugins.training.graph_transformer.evaluation.provenance import registration_evidence
    planner, dataset, template = recorded_training
    if change != 'unrecorded':
        planner.train(dataset, configuration=template.config)
    altered = template.clone()
    if change == 'configuration': altered.config['seed'] += 1
    elif change == 'dataset': altered.dataset_manifest['dataset_id'] = '0'*64
    evidence = registration_evidence(planner, altered, versions={})
    assert evidence['status'] == 'unavailable' and 'journal_ref' not in evidence


@pytest.fixture
def completed_job(recorded_training, monkeypatch):
    """Два инфраструктурных этапа: durable job и отдельная регистрация результата."""
    from mission_planner.app import run_controller
    from mission_planner.app.job_manager import JobManager
    planner, dataset, template = recorded_training
    store = planner.artifact_store
    versions = read_json(planner, by_role(template, 'model-contract'))['versions']
    monkeypatch.setattr(run_controller, 'software_manifest', lambda **kwargs: versions)
    store.save(planner.project.name, planner.project)
    jobs = JobManager(store)
    with monkeypatch.context() as admission:
        admission.setattr('mission_planner.app.provenance.software_manifest', run_controller.software_manifest)
        job = jobs.enqueue(planner.project.name, 'train', dataset.name, {'configuration': template.config},
                           'fixture', planner.project.fingerprint())
    claim = jobs.claim(kind='trainer', job_id=job['id'])
    run_controller.execute_job(store.root, job['id'], claim['token'])
    finished = jobs.get(job['id'])
    assert finished['status'] == 'COMPLETE', finished
    return store, planner.project.name, job['id'], finished['result_name']


def test_worker_result_manifest_and_journal_survive_project_transfer(completed_job, tmp_path):
    from mission_planner.app.manipulator import MissionPlanner
    store, project_id, job_id, result_name = completed_job
    project = store.open(project_id)
    run = project.get_item(job_id)
    result = project.get_item(result_name)
    assert {'name': result.name, 'fingerprint': result.fingerprint()} in run.provenance['outputs']
    journal = by_role(run, 'msb-journal')
    assert journal.sha256 == run.journal_sha256
    original = json.loads((store.project_path(project_id)/'runs'/job_id/'journal.json').read_text())
    assert json.loads(store.read_artifact(project_id, journal)) == original
    planner = MissionPlanner(project, artifact_store=store, run_directory=tmp_path/'registration')
    entry = register_with_literal_benchmark(planner, result)
    evidence = read_json(planner, by_role(entry, 'model-training-evidence'))
    assert evidence['status'] == 'recorded' and evidence['source'] == 'worker'
    assert evidence['runs'][0]['run_id'] == job_id
    manifest = read_json(planner, evidence['runs'][0]['manifest_ref'])
    assert manifest == run.to_dict()
    store.save(project_id, project)
    archive = store.export_bundle(project_id, tmp_path/'project.tar.gz')
    imported = store.import_bundle('copied', archive)
    other = MissionPlanner(imported, artifact_store=store)
    copied = read_json(other, by_role(imported.get_item(entry.name), 'model-training-evidence'))
    assert copied == evidence
    assert read_json(other, copied['runs'][0]['journal_ref']) == original


@pytest.mark.parametrize('damage,code', [('journal', 'ARTIFACT_CORRUPTED'),
                                       ('reference', 'TRAINING_JOURNAL_MISMATCH'),
                                       ('versions', 'TRAINING_VERSION_MISMATCH')])
def test_registration_rejects_corrupted_training_evidence(completed_job, tmp_path, damage, code):
    from mission_planner.app.manipulator import MissionPlanner
    store, project_id, job_id, result_name = completed_job
    project = store.open(project_id)
    source = project.get_item(job_id)
    if damage == 'journal':
        ref = by_role(source, 'msb-journal')
        (store.project_path(project_id)/ref.relative_path).write_bytes(b'x'*ref.size_bytes)
    elif damage == 'reference': source.journal_sha256 = '0'*64
    else: source.versions['changed'] = True
    if damage != 'journal':
        with pytest.raises(Exception, match='PUBLISHED_RESULT_CHANGED'):
            MissionPlanner(project, artifact_store=store, run_directory=tmp_path/'registration')
        return
    planner = MissionPlanner(project, artifact_store=store, run_directory=tmp_path/'registration')
    before = project.to_dict()
    with pytest.raises(Exception, match=code):
        planner.register_model(project.get_item(result_name))
    assert project.to_dict() == before


def test_generic_run_evidence_keeps_existing_result_and_deduplicates_names(tmp_path):
    from mission_planner.app.run_artifacts import publish_run_evidence
    from mission_planner.domain import DataProduct, RunManifest
    from mission_planner.storage.local_project_store import ProjectStore, atomic_json
    store = ProjectStore(tmp_path/'data'); project = store.create('generic')
    result = DataProduct(name='existing', format_id='laboratory-1.0', data={'sample': 1.})
    manifest = RunManifest(name='run', project_fingerprint=project.fingerprint(), scenario_hash='0'*64,
                           started_at='2026-01-01T00:00:00Z')
    directory = store.project_path(project.name)/'runs'/'fixture'; directory.mkdir()
    atomic_json(directory/'journal.json', [])
    publish_run_evidence(store, project.name, directory, manifest, [], result=result)
    assert manifest.provenance['outputs'] == [{'name': result.name, 'fingerprint': result.fingerprint()}]
    another = manifest.clone(); another.artifacts = []
    publish_run_evidence(store, project.name, directory, another, [result], result=result)
    assert another.provenance == manifest.provenance


def test_registration_verifies_worker_journal_without_loading_it(completed_job, tmp_path, monkeypatch):
    from mission_planner.app.manipulator import MissionPlanner
    store, project_id, _job_id, result_name = completed_job
    original = store.read_artifact
    def read(project_id, reference):
        assert reference.role != 'msb-journal', 'Journal verification must stream its hash, not load the JSON'
        return original(project_id, reference)
    monkeypatch.setattr(store, 'read_artifact', read)
    project = store.open(project_id)
    planner = MissionPlanner(project, artifact_store=store, run_directory=tmp_path/'registration')
    result = register_with_literal_benchmark(planner, project.get_item(result_name))
    assert result.provenance['training_evidence'] == 'recorded'
