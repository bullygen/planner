"""Данные L5 для проверки регистрации модели, отчёта и переноса проекта."""

from copy import deepcopy
from types import SimpleNamespace as NS

import pytest


def contract_inputs():
    """Метаданные вымышленного прибора, без физической задачи или labels."""
    from planner.plugins.training.graph_transformer.model.graph import (
        EDGE_FEATURES, FEATURE_SCHEMA, NODE_FEATURES, STATE_FEATURES,
    )
    from planner.storage.local_project_store import digest

    def statistics(width):
        return {'count': 1, 'mean': [0.]*width, 'scale': [1.]*width, 'minimum': [0.]*width, 'maximum': [0.]*width}
    manifest = {'feature_schema': FEATURE_SCHEMA, 'action_schema': 'goal-order-1.0',
        'supported_domains': ['laboratory'], 'constraint_types': [], 'type_vocabulary': ['goal', 'global'],
        'normalization': {key: statistics(width) for key, width in
                          [('node', len(NODE_FEATURES)), ('edge', len(EDGE_FEATURES)), ('state', 2*len(STATE_FEATURES))]},
        'target_normalization': {'fixture_metric': statistics(1)}}
    from planner.plugins.training.graph_transformer.metrics.label_sources import source
    manifest['head_label_sources'] = {head: {'source': origin, 'counts': {'train': 1}} for head, origin in {
        'policy': source('teacher', 'L2', 'teacher_actions', 'structural_only'),
        'p_structural_feasible': source('fast', 'L2', 'checked_plan.status', 'structural', '1'),
        'fixture_metric': source('fast', 'L2', 'fixture', 'literal', '1')}.items()}
    manifest.update(schema_version='planner-dataset-manifest-1.0', created_at='2026-01-01T00:00:00Z',
        instance_count=1, episode_count=1, expensive_rollout_count=0, sources={'fixture': 1}, splits={'train': 1},
        domain_versions={'model_schema': ['1.0'], 'graph_schema': [FEATURE_SCHEMA]},
        simulators=[{'kind': 'twin', 'engine_id': 'laboratory_twin', 'version': '1.0.0',
                     'implementation_digest': 'b'*64, 'contract_version': '1.0', 'selection': 'configured',
                     'domains': ['laboratory'], 'splits': ['train']}], l4_generators=[],
        random_seeds=[13], sampling_policy={'fixture': True},
        hashes={role: 'c'*64 for role in ('instances-index', 'episodes-index', 'prefix-index', 'ranking-index')})
    manifest['statistics'] = {'normalization': deepcopy(manifest['normalization']),
        'target_normalization': deepcopy(manifest['target_normalization']), 'measured_by_split': {},
        'prefix_count': 1, 'ranking_pair_count': 0, 'expensive_label_count': 0, 'full_native_calls': 0}
    manifest['dataset_id'] = digest(manifest)
    configuration = {'seed': 13, 'stages': [{'name': 'gds_imitation_pretrain', 'epochs': 1}]}
    versions = {'scope': 'contract fixture only'}
    arguments = {'architecture': {'hidden_size': 32, 'layers': 1, 'attention_heads': 1, 'feedforward_size': 32, 'dropout': 0.},
        'head_usage': {'policy': 1},
        'parameter_count': 1, 'heads': ['fixture_metric'], 'stages': configuration['stages'],
        'identity': digest({'configuration': configuration, 'dataset': manifest['dataset_id'], 'versions': versions}),
        'weights_sha256': 'a'*64, 'versions': versions, 'selected': {'stage': 'gds_imitation_pretrain', 'epoch': 1},
        'simulator_requirements': {'engines': [{'simulator': 'laboratory_twin', 'adapter_min_version': '1.0.0',
                                              'implementation_digest': 'b'*64, 'domains': ['laboratory']}]}}
    return manifest, configuration, arguments


def check_model_label(manifest, head, *, missing, code):
    """Model preserves the measured source. A valid checksum cannot hide a missing attribute."""
    from planner.errors import PlannerError
    from planner.plugins.training.graph_transformer.data.manifests import validate_dataset_manifest
    from planner.plugins.training.graph_transformer.model.contracts import build_model_contract
    from planner.storage.local_project_store import digest

    _, _, args = contract_inputs()
    args.update(heads=[head], head_usage={head: 2},
        stages=[{'name': name, 'epochs': 1} for name in ('gds_imitation_pretrain', 'simulator_value_training')],
        selected={'stage': 'simulator_value_training', 'epoch': 2})
    model = build_model_contract(manifest, **args)
    assert model['head_label_sources'][head]['label_source'] == manifest['head_label_sources'][head]['source']
    bad = deepcopy(manifest)
    del bad['head_label_sources'][head]['source'][missing]
    bad['dataset_id'] = digest({key: value for key, value in bad.items() if key != 'dataset_id'})
    with pytest.raises(PlannerError, match=code):
        validate_dataset_manifest(bad)


def complete_contract(**overrides):
    """Тот же producer, который вызывается trainer после публикации весов."""
    from planner.plugins.training.graph_transformer.model.contracts import build_model_contract

    manifest, _, arguments = contract_inputs()
    return build_model_contract(manifest, **{**arguments, **overrides})


@pytest.fixture
def registry_fixture(tmp_path):
    """Создайте запись обучения без загрузки весов."""
    from planner.plugins.training.graph_transformer.model.contracts import build_model_contract

    from planner import MissionPlanner
    from planner.domain import TrainingRun
    from planner.plugins.training.core.storage import publish_json
    from planner.storage.local_project_store import ProjectStore
    store = ProjectStore(tmp_path / 'data')
    planner = MissionPlanner(store.create('registry'), artifact_store=store, run_directory=tmp_path / 'run')
    manifest, configuration, arguments = contract_inputs()
    weights = store.put_artifact(planner.project.name, b'opaque fixture: not a trained model', role='model-weights')
    contract = build_model_contract(manifest, **{**arguments, 'weights_sha256': weights.sha256})
    from planner.plugins.training.graph_transformer.workflow.results import begin_training_context
    context = begin_training_context(planner, NS(name='fixture-dataset'), configuration, contract['versions'], {'device': 'fixture_cpu'})
    context['run_metadata']['started_at'] = '2026-01-01T00:00:00Z'
    context['run_metadata']['finished_at'] = '2026-01-01T00:00:01Z'
    def training_run(change=None):
        value = deepcopy(contract)
        if change: change(value)
        return TrainingRun(name='fixture-run', state='COMPLETE', config=configuration, dataset_manifest=manifest,
            provenance={'training_result_context': deepcopy(context)},
            metrics={'history': [{'epoch': 1, 'stage': 'gds_imitation_pretrain', 'train': {'label_counts': {'policy': 1}}}]},
            artifacts=[weights, publish_json(planner, 'model-contract', value), publish_json(planner, 'dataset-manifest', manifest)])
    return planner, training_run


@pytest.fixture
def recorded_training(registry_fixture, monkeypatch):
    """MSB вызывает тот же Train handler, но не optimizer или научные модели."""
    from planner.domain import DatasetManifest
    from planner.plugins.training.core.storage import by_role

    from planner.plugins.training.graph_transformer.learning import trainer as learning
    planner, make_run = registry_fixture
    run = make_run()
    dataset = DatasetManifest(name='fixture-dataset', manifest=run.dataset_manifest,
                              artifacts=[by_role(run, 'dataset-manifest')])
    planner.project.add_item(dataset)
    monkeypatch.setattr(learning, 'train_model', lambda *args: run.clone())
    return planner, planner.project.get_item(dataset.name), run


@pytest.fixture
def result_fixture(registry_fixture, monkeypatch):
    from planner.domain import BenchmarkRun
    from planner.plugins.training.core.storage import by_role, publish_json, read_json
    from planner.plugins.training.graph_transformer.evaluation.benchmark_evidence import publish_summary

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
    planner.project.add_item(run)
    run = planner.project.get_item(run.name)
    def benchmark(role, *, passed=True, fresh=True, summary=True):
        from tests.fixtures.benchmark import admission_evidence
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
