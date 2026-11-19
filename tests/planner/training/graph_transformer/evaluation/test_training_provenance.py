"""Training §34: настоящая MSB маршрутизация, trainer заменён выдачей fixture.

Ни датасет, ни веса не генерируются обучением. Файлы содержат только малые
метаданные/opaque bytes; проверяется происхождение результата и переносимость.
"""

import pytest

from planner.domain import DatasetManifest
from planner.plugins.training.core.storage import by_role, read_json
from tests.planner.training.graph_transformer.evaluation.benchmark_fixtures import register_with_literal_benchmark
from tests.planner.training.graph_transformer.model.test_model_contract import registry_fixture


@pytest.fixture
def recorded_training(registry_fixture, monkeypatch):
    """MSB вызывает тот же Train handler, но не optimizer или научные модели."""
    from planner.plugins.training.graph_transformer.learning import trainer as learning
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

    from planner.plugins.training.graph_transformer.evaluation.provenance import registration_evidence
    from planner.plugins.training.graph_transformer.learning.optimization import (
        optimization_configuration,
    )
    from tests.planner.fixtures.training import smoke_training_configuration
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
    from planner.plugins.training.core.storage import publish_json
    from planner.plugins.training.graph_transformer.learning import trainer as learning
    from planner.plugins.training.graph_transformer.learning.optimization import (
        optimization_configuration,
    )
    from tests.planner.fixtures.training import smoke_training_configuration
    from planner.storage.local_project_store import digest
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
    from planner.plugins.training.graph_transformer.evaluation.provenance import registration_evidence
    planner, dataset, template = recorded_training
    if change != 'unrecorded':
        planner.train(dataset, configuration=template.config)
    altered = template.clone()
    if change == 'configuration': altered.config['seed'] += 1
    elif change == 'dataset': altered.dataset_manifest['dataset_id'] = '0'*64
    evidence = registration_evidence(planner, altered, versions={})
    assert evidence['status'] == 'unavailable' and 'journal_ref' not in evidence
