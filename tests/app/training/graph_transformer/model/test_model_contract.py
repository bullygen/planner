"""Training §§33–34: небольшие JSON/opaque weights; нет обучения и симуляции."""

from copy import deepcopy

import pytest

from planner.plugins.training.graph_transformer.model.contracts import build_model_contract
from planner.plugins.training.graph_transformer.model.graph import (
    EDGE_FEATURES,
    FEATURE_SCHEMA,
    NODE_FEATURES,
    STATE_FEATURES,
)
from planner.storage.local_project_store import digest


def contract_inputs():
    """Метаданные вымышленного прибора, без физической задачи или labels."""
    def statistics(width):
        return {'count': 1, 'mean': [0.]*width, 'scale': [1.]*width, 'minimum': [0.]*width, 'maximum': [0.]*width}
    manifest = {'feature_schema': FEATURE_SCHEMA, 'action_schema': 'goal-order-1.0',
        'supported_scenarios': ['laboratory'], 'constraint_types': [], 'type_vocabulary': ['goal', 'global'],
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
        domain_versions={'scenario_schema': ['1.0'], 'graph_schema': [FEATURE_SCHEMA]},
        simulators=[{'kind': 'twin', 'engine_id': 'laboratory_twin', 'version': '1.0.0',
                     'implementation_digest': 'b'*64, 'contract_version': '1.0', 'selection': 'configured',
                     'scenarios': ['laboratory'], 'splits': ['train']}], l4_generators=[],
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
                                              'implementation_digest': 'b'*64, 'scenarios': ['laboratory']}]}}
    return manifest, configuration, arguments


@pytest.fixture
def registry_fixture(tmp_path):
    """Полный TrainingRun fixture; байты весов здесь никогда не десериализуются."""
    from planner import MissionPlanner
    from planner.domain import TrainingRun
    from planner.plugins.training.core.storage import publish_json
    from planner.storage.local_project_store import ProjectStore
    store = ProjectStore(tmp_path / 'data')
    planner = MissionPlanner(store.create('registry'), artifact_store=store, run_directory=tmp_path / 'run')
    manifest, configuration, arguments = contract_inputs()
    weights = store.put_artifact(planner.project.name, b'opaque fixture: not a trained model', role='model-weights')
    contract = build_model_contract(manifest, **{**arguments, 'weights_sha256': weights.sha256})
    def training_run(change=None):
        value = deepcopy(contract)
        if change: change(value)
        return TrainingRun(name='fixture-run', state='COMPLETE', config=configuration, dataset_manifest=manifest,
            metrics={'history': [{'epoch': 1, 'stage': 'gds_imitation_pretrain', 'train': {'label_counts': {'policy': 1}}}]},
            artifacts=[weights, publish_json(planner, 'model-contract', value), publish_json(planner, 'dataset-manifest', manifest)])
    return planner, training_run

__test__ = False
