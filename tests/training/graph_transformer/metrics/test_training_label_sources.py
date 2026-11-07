"""Labels и головы: готовые episodes/metadata и loss на константах, без обучения."""

from copy import deepcopy
from types import SimpleNamespace as NS

import pytest

from mission_planner.domain.plans import schedule_hash
from mission_planner.errors import PlannerError
from mission_planner.plugins.training.core.storage import by_role, publish_json, read_json
from mission_planner.plugins.training.graph_transformer.data.episode_contract import validate_episode
from mission_planner.plugins.training.graph_transformer.metrics.label_sources import (
    add_sources,
    merge_sources,
    trained_usage,
)
from training.graph_transformer.data.test_dataset_manifest import manifest_factory
from training.graph_transformer.data.test_training_episode_contract import ready_episode
from training.graph_transformer.evaluation.benchmark_fixtures import register_with_literal_benchmark
from training.graph_transformer.model.test_model_contract import (
    complete_contract,
    contract_inputs,
    registry_fixture,
)


def science_episode(data, fidelity):
    data.plan.scenario.config['objectives'] = [{'name': 'score', 'source': 'science', 'metric': 'score', 'unit': '1', 'direction': 'max'}]
    labels = deepcopy(data.labels)
    labels.update(simulation_success=True, science={'fidelity': fidelity, 'metrics': {'score': 2.}, 'provenance': {'training_labels': {'metrics': {
        'score': {'producer': 'laboratory.score', 'quantity': 'score', 'unit': '1', 'fidelity': fidelity,
                  'label_kind': 'fast_estimate' if fidelity == 'proxy' else 'validated_science_outcome'}}}}}, objectives={'score': 2.})
    labels['provenance']['plan_hash'] = schedule_hash(data.plan)
    return data.make(labels)[0]


@pytest.mark.parametrize('success', [None, False, True])
def test_fast_and_physical_labels_have_separate_sources(ready_episode, success):
    labels = deepcopy(ready_episode.labels)
    labels['simulation_success'] = success
    value, _ = ready_episode.make(labels)
    assert value['fast_labels'] == {'l2_feasible': True, 'constraint_score': None, 'estimated_duration': 3., 'estimated_objectives': {}}
    assert value['expensive_labels']['simulation_success'] is success
    sources = value['label_sources']
    assert sources['duration_s']['tier'] == sources['p_structural_feasible']['tier'] == 'fast'
    assert ('p_simulation_success' in sources) is (success is not None)
    assert ('resource:memory_bytes' in sources) is (success is not None)
    if success is not None:
        assert sources['resource:memory_bytes']['field'] == 'physical_outcome.memory_bytes'
        assert sources['p_simulation_success']['stage'] == 'L3'
    else:
        assert value['expensive_labels']['physical_outcome'] is None
    assert value['expensive_labels']['l4_science'] is None


def test_proxy_science_remains_proxy_and_cannot_merge_into_another_fidelity(ready_episode):
    proxy = science_episode(ready_episode, 'proxy')
    synthetic = science_episode(ready_episode, 'synthetic')
    assert proxy['label_sources']['objective:score']['fidelity'] == 'proxy'
    assert proxy['label_sources']['objective:score']['stage'] == 'L4'
    assert proxy['fast_labels']['estimated_objectives'] == {}
    assert proxy['expensive_labels']['l4_science']['fidelity'] == 'proxy'
    first, second = {}, {}
    add_sources(first, proxy); add_sources(second, synthetic)
    with pytest.raises(PlannerError, match='LABEL_SOURCE_CONFLICT'):
        add_sources(first, synthetic)
    with pytest.raises(PlannerError, match='LABEL_SOURCE_CONFLICT'):
        merge_sources(first, second)


@pytest.mark.parametrize('damage', ['source', 'expensive', 'missing', 'unknown_metric'])
def test_episode_rejects_forged_or_missing_label_origin(ready_episode, damage):
    value, _ = ready_episode.make()
    if damage == 'source': value['label_sources']['duration_s']['tier'] = 'expensive'
    elif damage == 'expensive': value['expensive_labels']['simulation_success'] = True
    elif damage == 'missing': del value['label_sources']['duration_s']
    else: value['metrics']['invented'] = 123.
    with pytest.raises(PlannerError, match='LABEL_SOURCE_INVALID'):
        validate_episode(value)


def test_unknown_objective_source_is_not_inferred_from_its_value(ready_episode):
    labels = deepcopy(ready_episode.labels); labels['objectives'] = {'unregistered': 3.}
    with pytest.raises(PlannerError, match='LABEL_SOURCE_INVALID'):
        ready_episode.make(labels)


def test_manifest_sources_count_each_split_and_survive_dataset_merge(manifest_factory):
    planner, make = manifest_factory
    base, _ = make(splits=('train', 'validation', 'test', 'ood_test'), unused=False)
    delta, _ = make(prefix='delta', splits=('train',), unused=False)
    sources = base.manifest['head_label_sources']
    assert sources['duration_s']['counts'] == {'train': 2, 'validation': 1, 'test': 1, 'ood_test': 1}
    assert sources['p_simulation_success']['counts'] == {'validation': 1, 'test': 1, 'ood_test': 1}
    result = planner.merge_datasets(base, delta=delta)
    assert result.manifest['head_label_sources']['duration_s']['counts']['train'] == 4
    assert result.manifest['head_label_sources']['p_simulation_success'] == sources['p_simulation_success']


def test_source_mismatch_precedes_tensor_allocation(ready_episode, monkeypatch):
    from mission_planner.plugins.training.graph_transformer.learning import trainer as learning
    value, _ = ready_episode.make()
    manifest = {'head_label_sources': {}}
    def forbidden(*args, **kwargs): pytest.fail('No tensors or model call expected')
    monkeypatch.setattr(learning, 'tensor_graph', forbidden)
    with pytest.raises(PlannerError, match='LABEL_SOURCE_MISMATCH'):
        learning.episode_forward(ready_episode.planner, forbidden, manifest, value)


def test_loss_reports_only_available_heads_without_updating_any_weights(ready_episode, monkeypatch):
    import torch

    from mission_planner.plugins.training.graph_transformer.learning import trainer as learning
    value, _ = ready_episode.make()
    output = {name: torch.zeros((1, 3)) for name in ('l1_values', 'l2_values')}
    monkeypatch.setattr(learning, 'episode_forward', lambda *args, **kwargs: (output, None))
    loss, metrics = learning.episode_loss(None, NS(regression_heads=['duration_s']),
        {'target_normalization': {'duration_s': {'mean': [3.], 'scale': [1.]}}}, value,
        'simulator_value_training', {}, 'cpu')
    assert loss.isfinite() and not loss.requires_grad
    assert metrics['_label_heads'] == ['duration_s', 'p_structural_feasible']


def test_checkpoint_counts_use_actual_train_updates_not_available_or_future_labels():
    from mission_planner.plugins.training.graph_transformer.model.contracts import build_model_contract
    history = [{'epoch': 1, 'train': {'label_counts': {'policy': 2}}, 'validation': {'label_counts': {'policy': 90}}},
               {'epoch': 2, 'train': {'label_counts': {'p_structural_feasible': 1}}},
               {'epoch': 3, 'train': {'label_counts': {'fixture_metric': 9}}}]
    usage = trained_usage(history, 2)
    assert usage == {'policy': 2, 'p_structural_feasible': 1}
    manifest, _, arguments = contract_inputs()
    contract = build_model_contract(manifest, **(arguments | {'head_usage': usage,
        'stages': [{'name': name, 'epochs': 1} for name in ('gds_imitation_pretrain', 'simulator_value_training')],
        'selected': {'stage': 'simulator_value_training', 'epoch': 2}}))
    sources = contract['head_label_sources']
    assert sources['policy']['train_label_count'] == 2
    assert sources['p_structural_feasible']['trained'] is True
    assert sources['fixture_metric'] == {'trained': False, 'label_source': None, 'train_label_count': 0}
    assert sources['p_simulation_success']['trained'] is False
    with pytest.raises(PlannerError, match='MODEL_LABEL_SOURCE_MISSING'):
        trained_usage([{'epoch': 1, 'train': {}}], 1)


def test_untrained_outputs_are_not_published_as_probabilities_or_science(monkeypatch):
    import torch

    from mission_planner.plugins.training.graph_transformer.inference import engine as inference
    contract = complete_contract()
    monkeypatch.setattr(inference, 'prefix_state', lambda *args, **kwargs: [])
    monkeypatch.setattr(inference, 'tensor_graph', lambda *args: {})
    monkeypatch.setattr(inference, 'tensor_states', lambda *args: [])
    bundle = NS(contract=contract, model=lambda *args: {'l2_values': torch.tensor([[10., 10., 123.]])})
    value = inference.value_prediction(bundle, None, NS(actions=[]), {'goal_ids': []})
    assert value['metrics'] == {} and value['p_structural_feasible'] is value['p_simulation_success'] is None
    assert value['head_label_sources'] == contract['head_label_sources']


def test_l1_untrained_objective_uses_explicit_baseline_before_screening(registry_fixture, monkeypatch, tmp_path):
    from mission_planner.plugins.outer.optimization import learned
    from mission_planner.plugins.training.graph_transformer.model import graph
    planner, make = registry_fixture
    entry = register_with_literal_benchmark(planner, make())
    intent = NS(scenario=NS(sandbox=True, config={'learned_outer': {'model_entry': entry.name,
                                                'offspring_multiplier': 2, 'exploration_fraction': .25, 'ood_range_tolerance': 0.},
                                                'objectives': [{'name': 'score'}]}))
    contract = {'trained_stages': ['gds_imitation_pretrain', 'simulator_value_training'],
                'regression_heads': ['objective:score'],
                'head_label_sources': {'objective:score': {'trained': False}}}
    monkeypatch.setattr(graph, 'build_graph', lambda *args, **kwargs: {})
    calls = []
    def baseline(*args, **kwargs):
        calls.append('literal_baseline')
        return {'fixture': True}
    monkeypatch.setattr(learned, 'OuterOptimizer', lambda **kwargs: NS(optimize=baseline))
    result = learned.LearnedOuterOptimizer(planner).optimize(intent, [], None, tmp_path,
        bundle=NS(contract=contract, ood=lambda *args, **kwargs: {'detected': False}))
    assert result == {'fixture': True, 'learned_fallback': 'L1_OBJECTIVE_HEAD_NOT_TRAINED'}
    assert calls == ['literal_baseline']


@pytest.mark.parametrize('damage', ['source', 'count', 'history'])
def test_registration_checks_sources_against_saved_dataset_and_history(registry_fixture, damage):
    planner, make = registry_fixture
    run = make()
    contract = read_json(planner, by_role(run, 'model-contract'))
    if damage == 'source': contract['head_label_sources']['policy']['label_source']['fidelity'] = 'invented'
    elif damage == 'count': contract['head_label_sources']['policy']['train_label_count'] = 2
    else: run.metrics['history'][0]['train']['label_counts'] = {}
    reference = publish_json(planner, 'model-contract', contract)
    run.artifacts = [reference if item.role == 'model-contract' else item for item in run.artifacts]
    response = planner.register_model(run, raise_on_error=False)
    assert not response.ok and response.error_type == 'PlannerError'
    assert 'MODEL_LABEL_SOURCE_MISMATCH' in response.error
