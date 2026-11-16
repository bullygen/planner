"""Training §§33–34: небольшие JSON/opaque weights; нет обучения и симуляции."""

from copy import deepcopy
from types import SimpleNamespace as NS

import pytest

from mission_planner.errors import PlannerError
from mission_planner.plugins.training.graph_transformer.model.contracts import (
    build_model_contract,
    validate_model_contract,
)
from mission_planner.plugins.training.graph_transformer.model.graph import (
    EDGE_FEATURES,
    FEATURE_SCHEMA,
    NODE_FEATURES,
    STATE_FEATURES,
)
from mission_planner.storage.local_project_store import digest
from training.graph_transformer.evaluation.benchmark_fixtures import register_with_literal_benchmark


def contract_inputs():
    """Метаданные вымышленного прибора, без физической задачи или labels."""
    def statistics(width):
        return {'count': 1, 'mean': [0.]*width, 'scale': [1.]*width, 'minimum': [0.]*width, 'maximum': [0.]*width}
    manifest = {'feature_schema': FEATURE_SCHEMA, 'action_schema': 'goal-order-1.0',
        'supported_scenarios': ['laboratory'], 'constraint_types': [], 'type_vocabulary': ['goal', 'global'],
        'normalization': {key: statistics(width) for key, width in
                          [('node', len(NODE_FEATURES)), ('edge', len(EDGE_FEATURES)), ('state', 2*len(STATE_FEATURES))]},
        'target_normalization': {'fixture_metric': statistics(1)}}
    from mission_planner.plugins.training.graph_transformer.metrics.label_sources import source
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


def complete_contract(**overrides):
    """Тот же producer, который вызывается trainer после публикации весов."""
    manifest, _, arguments = contract_inputs()
    return build_model_contract(manifest, **{**arguments, **overrides})


def test_producer_returns_complete_independent_contract_without_training():
    manifest, _, arguments = contract_inputs()
    original = deepcopy((manifest, arguments))
    contract = build_model_contract(manifest, **arguments)
    assert validate_model_contract(contract) == contract
    contract['normalization']['node']['scale'][0] = 2.
    contract['simulator_requirements']['engines'][0]['scenarios'].append('changed')
    assert (manifest, arguments) == original
    assert contract['hard_constraints_external'] is contract['final_validation_required'] is True
    assert contract['ood_policy'] == 'fallback_to_gds'


@pytest.mark.parametrize('field', ['model_id', 'role', 'architecture', 'input_schema', 'action_schema',
    'output_heads', 'hard_constraints_external', 'supported_scenarios', 'domain_versions', 'training_dataset_id',
    'training_run_id', 'simulator_requirements', 'normalization', 'ood_policy', 'final_validation_required', 'inference_modes'])
def test_required_contract_metadata_is_rejected_when_missing(field):
    contract = complete_contract()
    del contract[field]
    with pytest.raises(PlannerError, match='MODEL_CONTRACT_INVALID'):
        validate_model_contract(contract)


@pytest.mark.parametrize('kind', ['external_false', 'external_integer', 'validation_false', 'ood_policy',
    'heads', 'normalization_width', 'scale_zero', 'nonfinite', 'bounds', 'target_missing',
    'scenario_missing', 'engine_duplicate', 'attention_width', 'feature_version', 'stage_order', 'checkpoint_split', 'schema'])
def test_inconsistent_contract_is_rejected(kind):
    contract = complete_contract()
    if kind == 'external_false': contract['hard_constraints_external'] = False
    elif kind == 'external_integer': contract['hard_constraints_external'] = 1
    elif kind == 'validation_false': contract['final_validation_required'] = False
    elif kind == 'ood_policy': contract['ood_policy'] = 'ignore'
    elif kind == 'heads': contract['output_heads'] = ['policy', 'invented']
    elif kind == 'normalization_width': contract['normalization']['node']['mean'].pop()
    elif kind == 'scale_zero': contract['normalization']['state']['scale'][0] = 0.
    elif kind == 'nonfinite': contract['architecture_parameters']['dropout'] = float('nan')
    elif kind == 'bounds': contract['normalization']['edge']['minimum'][0] = 2.
    elif kind == 'target_missing': contract['target_normalization'] = {}
    elif kind == 'scenario_missing': contract['supported_scenarios'].append('another')
    elif kind == 'engine_duplicate': contract['simulator_requirements']['engines'] *= 2
    elif kind == 'attention_width': contract['architecture_parameters']['attention_heads'] = 3
    elif kind == 'feature_version': contract['domain_versions']['feature_schema'] = 'older'
    elif kind == 'stage_order': contract['trained_stages'] = ['simulator_value_training']
    elif kind == 'checkpoint_split': contract['checkpoint_selection']['split'] = 'test'
    else: contract['input_schema'] = 'unknown'
    with pytest.raises(PlannerError, match='MODEL_(CONTRACT_INVALID|SCHEMA_UNSUPPORTED)'):
        validate_model_contract(contract)


@pytest.fixture
def registry_fixture(tmp_path):
    """Полный TrainingRun fixture; байты весов здесь никогда не десериализуются."""
    from mission_planner.app.manipulator import MissionPlanner
    from mission_planner.domain import TrainingRun
    from mission_planner.plugins.training.core.storage import publish_json
    from mission_planner.storage.local_project_store import ProjectStore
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


def test_registration_preserves_training_record_dataset_and_experimental_state(registry_fixture):
    from mission_planner.domain import ModelRegistryEntry
    from mission_planner.plugins.training.core.storage import by_role, read_json
    planner, make_run = registry_fixture
    run = make_run(); original = run.to_dict()
    entry = register_with_literal_benchmark(planner, run)
    assert run.to_dict() == original
    assert entry.state == 'EXPERIMENTAL'
    assert read_json(planner, by_role(entry, 'model-training-record')) == original
    assert read_json(planner, by_role(entry, 'dataset-manifest')) == run.dataset_manifest
    assert entry.provenance['training_run_id'] == entry.contract['training_run_id']
    assert {'register_model', 'promote_model'} <= planner.get_catalogue()['operations'].keys()
    planner.artifact_store.save(planner.project.name, planner.project)
    restored = planner.artifact_store.open(planner.project.name).get_item(entry.name)
    assert isinstance(restored, ModelRegistryEntry) and restored.to_dict() == entry.to_dict()


@pytest.mark.parametrize('case,code', [('incomplete', 'MODEL_TRAINING_INCOMPLETE'), ('contract', 'MODEL_CONTRACT_INVALID'),
    ('dataset', 'DATASET_MANIFEST_MISMATCH'), ('config', 'MODEL_TRAINING_MISMATCH'), ('weights', 'MODEL_WEIGHTS_MISMATCH')])
def test_invalid_registration_does_not_publish_entry(registry_fixture, case, code):
    from mission_planner.plugins.training.core.storage import by_role
    planner, make_run = registry_fixture
    run = make_run(lambda value: value.pop('normalization')) if case == 'contract' else make_run()
    if case == 'incomplete': run.state = 'FAILED'
    elif case == 'dataset': run.dataset_manifest['dataset_id'] = '0'*64
    elif case == 'config': run.config['seed'] += 1
    elif case == 'weights':
        reference = by_role(run, 'model-weights')
        (planner.artifact_store.project_path(planner.project.name)/reference.relative_path).write_bytes(b'x'*reference.size_bytes)
    before = planner.project.to_dict()
    with pytest.raises(Exception, match=code):
        planner.register_model(run)
    assert planner.project.to_dict() == before


def test_simulator_requirements_come_only_from_selected_train_profiles(tmp_path):
    from mission_planner.domain import DatasetManifest
    from mission_planner.plugins.training.core.storage import publish_json, publish_records
    from mission_planner.plugins.training.graph_transformer.model.contracts import (
        dataset_simulator_requirements,
    )
    from mission_planner.storage.local_project_store import ProjectStore
    store = ProjectStore(tmp_path)
    calls = []
    def engine(kind, name):
        calls.append((kind, name))
        assert kind == 'twin' and name == 'laboratory_twin'
        return NS(spec=NS(plugin_id=name, plugin_version='1.0.0', implementation_digest='b'*64, scenarios=['laboratory']))
    planner = NS(artifact_store=store, project=store.create('profiles'), run_directory=tmp_path/'run', registry=NS(get=engine))
    reference = publish_json(planner, 'training-instance', {'intent': {'scenario': {
        'scenario': 'laboratory', 'profile': {'twin': 'laboratory_twin'}}}})
    index, _ = publish_records(planner, 'instances-index', [{'split': 'train', 'reference': reference.to_dict()},
                                                           {'split': 'test', 'reference': {'must_not_be_read': True}}])
    result = dataset_simulator_requirements(planner, DatasetManifest(name='fixture', artifacts=[index]))
    assert result == complete_contract()['simulator_requirements']
    assert calls == [('twin', 'laboratory_twin')]


def test_promotion_is_explicit_immutable_and_requires_saved_evidence(registry_fixture, monkeypatch):
    """Проверяется механизм допуска; fixture gates не подтверждают качество модели."""
    from mission_planner.domain import BenchmarkRun
    from mission_planner.plugins.training.core.storage import publish_json
    from mission_planner.plugins.training.graph_transformer.evaluation import approval
    planner, make_run = registry_fixture
    entry = register_with_literal_benchmark(planner, make_run())
    original = entry.to_dict()
    with pytest.raises(Exception, match='MODEL_PROMOTION_INVALID'):
        planner.promote_model(entry, state='PRODUCTION')
    with pytest.raises(Exception, match='BENCHMARK_REQUIRED'):
        planner.promote_model(entry, state='VALIDATED')
    monkeypatch.setattr(approval, 'software_manifest', lambda **kwargs: {'fixture': True})
    from training.graph_transformer.evaluation.benchmark_fixtures import admission_evidence, save_benchmark
    evidence = admission_evidence(model_hash=entry.contract['weights_sha256'],
        dataset_hash=entry.contract['training_dataset_id'], versions={'fixture': True})
    benchmark = save_benchmark(planner, evidence)
    planner.project.add_item(benchmark)
    validated = planner.promote_model(entry, state='VALIDATED', benchmark=benchmark.name)
    production = planner.promote_model(validated, state='PRODUCTION', benchmark=benchmark.name)
    retired = planner.promote_model(production, state='RETIRED')
    rejected = planner.promote_model(entry, state='REJECTED')
    assert entry.to_dict() == original and entry.state == 'EXPERIMENTAL'
    assert [validated.state, production.state, retired.state, rejected.state] == ['VALIDATED', 'PRODUCTION', 'RETIRED', 'REJECTED']
    assert set(production.benchmark['roles']) == {'l2'}
    for terminal in (retired, rejected):
        with pytest.raises(Exception, match='OPERATION_PARAMETERS_INVALID'):
            planner.promote_model(terminal, state='EXPERIMENTAL')
    planner.project.get_item(benchmark.name).metrics['gates']['cost_improvement'] = False
    with pytest.raises(Exception, match='BENCHMARK_EVIDENCE_MISMATCH'):
        planner.promote_model(entry, state='VALIDATED', benchmark=benchmark.name)


@pytest.mark.parametrize('modes', [[], ['teacher_assist'] * 3, ['teacher_assist', 'neural_guided_search', 'unknown_mode']])
def test_model_modes_must_cover_exactly_the_three_declared_protocols(modes):
    contract = complete_contract()
    contract['inference_modes'] = modes
    with pytest.raises(PlannerError, match='MODEL_CONTRACT_INVALID'):
        validate_model_contract(contract)
