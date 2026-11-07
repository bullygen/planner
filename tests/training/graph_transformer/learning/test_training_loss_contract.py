"""Training §27: аналитические значения loss, без backward, optimizer и solver."""

import math
from copy import deepcopy
from types import SimpleNamespace as NS

import pytest
import torch

from mission_planner.plugins.training.core.storage import by_role, iter_records, read_json
from mission_planner.plugins.training.graph_transformer.learning import trainer as learning
from training.graph_transformer.data.test_dataset_manifest import manifest_factory


def policy_output(monkeypatch):
    output = {'policy_log_probability': torch.tensor([[.25, .5, .25], [.5, .25, .25], [.25, .5, .25]]).log()}
    targets = torch.tensor([0, 1, 1])
    monkeypatch.setattr(learning, 'episode_forward', lambda *args, **kwargs: (output, targets))
    return output


@pytest.mark.parametrize('weight', [.25, 1., 2.])
def test_imitation_is_sum_over_eligible_teacher_actions(monkeypatch, weight):
    policy_output(monkeypatch)
    loss, metrics = learning.episode_loss(None, None, {}, {'policy_eligible': [True, False, True]},
                                        'gds_imitation_pretrain', {'loss_weights': {'policy': weight}}, 'cpu')
    assert float(loss) == pytest.approx(weight * math.log(8.))
    assert metrics['policy_nll'] == pytest.approx(math.log(8.))
    assert metrics['_label_heads'] == ['policy'] and not loss.requires_grad


def test_zero_policy_weight_skips_nll_and_does_not_claim_training(monkeypatch):
    policy_output(monkeypatch)
    def fail(*args, **kwargs):
        pytest.fail('Disabled loss must not be computed')
    monkeypatch.setattr(learning.F, 'nll_loss', fail)
    loss, metrics = learning.episode_loss(None, None, {}, {'policy_eligible': [True, False, True]},
        'gds_imitation_pretrain', {'loss_weights': {'policy': 0.}}, 'cpu')
    assert loss is None and metrics == {'_label_heads': []}


@pytest.mark.parametrize('weight', [0., .25, 2.])
def test_optional_continuous_loss_is_gaussian_nll_with_explicit_weight(monkeypatch, weight):
    output = policy_output(monkeypatch)
    output.update(start_fraction_mean=torch.tensor([.1, .4]),
                  start_fraction_log_scale=torch.tensor([.5, .25]).log())
    data = {'instance': {'graph': {'goal_ids': ['first', 'second'], 'horizon_s': 10.}},
            'plan': {'actions': [{'goal_id': 'second', 'start_s': 6.}, {'goal_id': 'first', 'start_s': 2.},
                                 {'goal_id': 'service', 'start_s': 0.}]}}
    def source(_, reference):
        assert weight > 0, 'Disabled continuous loss must not load targets'
        return data[reference]
    monkeypatch.setattr(learning, 'read_json', source)
    episode = {'policy_eligible': [True, False, True], 'instance_ref': 'instance', 'plan_ref': 'plan'}
    loss, metrics = learning.episode_loss(None, None, {}, episode, 'gds_imitation_pretrain',
                                        {'continuous_loss_weight': weight}, 'cpu')
    nll = sum(.5*((target-mu)/sigma)**2 + math.log(sigma) + .5*math.log(2*math.pi)
              for target, mu, sigma in ((.2, .1, .5), (.6, .4, .25))) / 2
    assert float(loss) == pytest.approx(math.log(8.) + weight*nll)
    assert ('continuous_nll' in metrics) is (weight > 0)
    if weight: assert metrics['continuous_nll'] == pytest.approx(nll)
    assert not loss.requires_grad


@pytest.mark.parametrize('success', [None, False, True])
def test_value_loss_adds_independent_available_components_and_skips_missing(monkeypatch, success):
    outcome = math.log(3.) if success is not None else float('nan')
    output = {'l1_values': torch.tensor([[math.log(3.), outcome, 1., float('nan')],
                                        [math.log(3.), outcome, 3., float('nan')]]),
              'l2_values': torch.tensor([[0., outcome, 2., float('nan')], [0., outcome, 4., float('nan')]])}
    monkeypatch.setattr(learning, 'episode_forward', lambda *args, **kwargs: (output, None))
    episode = {'structural_feasible': True, 'simulation_success': success, 'metrics': {'duration_s': 14.}}
    manifest = {'target_normalization': {'duration_s': {'mean': [10.], 'scale': [2.]}}}
    model = NS(regression_heads=['duration_s', 'resource:unavailable'])
    loss, metrics = learning.episode_loss(None, model, manifest, episode, 'simulator_value_training', {}, 'cpu')
    expected = math.log(4./3.) + math.log(2.) + 1. + 2.
    if success is not None: expected += 2 * (math.log(4./3.) if success else math.log(4.))
    assert float(loss) == pytest.approx(expected)
    assert torch.isfinite(loss) and not loss.requires_grad
    assert 'resource:unavailable' not in metrics['_label_heads']
    assert ('p_simulation_success' in metrics['_label_heads']) is (success is not None)


def test_no_imitation_label_means_no_loss_instead_of_fictitious_zero(monkeypatch):
    monkeypatch.setattr(learning, 'episode_forward', lambda *args, **kwargs: ({}, None))
    loss, metrics = learning.episode_loss(None, None, {}, {}, 'gds_imitation_pretrain', {}, 'cpu')
    assert loss is None and metrics == {'_label_heads': []}


@pytest.mark.parametrize('prediction_sign', [1., -1.])
@pytest.mark.parametrize('weights', [(1., 1.), (.25, 2.), (0., 2.)])
def test_pairwise_loss_matches_negative_log_sigmoid_per_objective_and_role(monkeypatch, prediction_sign, weights):
    episodes = {identity: {'episode_id': identity, 'instance_id': 'instance', 'family_id': 'family',
                           'split': 'train', 'metrics': {'objective:gain': gain, 'objective:cost': cost, 'objective:tie': 7.}}
                for identity, gain, cost in (('better', 2., 1.), ('worse', 1., 2.))}
    monkeypatch.setattr(learning, 'read_json', lambda _, reference: episodes[reference])
    def forward(_, model, manifest, episode, **kwargs):
        value = prediction_sign if episode['episode_id'] == 'better' else 0.
        return {role: torch.tensor([[0., 0., value, -value, 1e6]]) for role in ('l1_values', 'l2_values')}, None
    monkeypatch.setattr(learning, 'episode_forward', forward)
    heads = ['objective:gain', 'objective:cost', 'objective:tie']
    pair = {'better_id': 'better', 'worse_id': 'worse', 'better_ref': 'better', 'worse_ref': 'worse',
            'instance_id': 'instance', 'split': 'train', 'directions': dict(zip(heads, ['max', 'min', 'max']))}
    configuration = {'loss_weights': {'ranking': dict(zip(heads, [*weights, 1.]))}}
    loss, metrics = learning.pair_loss(None, NS(regression_heads=heads), {'family_splits': {'family': 'train'}}, pair, configuration, 'cpu')
    assert float(loss) == pytest.approx(2 * sum(weights) * math.log1p(math.exp(-prediction_sign)))
    assert metrics['_label_heads'] == [head for head, weight in zip(heads, weights) if weight]
    assert not loss.requires_grad


def test_weighted_outcomes_disable_nan_outputs_without_counting_their_labels(monkeypatch):
    output = {role: torch.tensor([[0., float('nan'), 3., float('nan')]]) for role in ('l1_values', 'l2_values')}
    monkeypatch.setattr(learning, 'episode_forward', lambda *args, **kwargs: (output, None))
    episode = {'structural_feasible': True, 'simulation_success': False,
               'metrics': {'cost': 1., 'disabled': 999.}}
    manifest = {'target_normalization': {'cost': {'mean': [0.], 'scale': [1.]}}}
    weights = {'p_structural_feasible': .25, 'p_simulation_success': 0., 'cost': 2., 'disabled': 0.}
    loss, metrics = learning.episode_loss(None, NS(regression_heads=['cost', 'disabled']), manifest, episode,
        'simulator_value_training', {'loss_weights': {'outcome': weights}}, 'cpu')
    assert float(loss) == pytest.approx(2 * (.25 * math.log(2.) + 2. * 4.))
    assert metrics['_label_heads'] == ['cost', 'p_structural_feasible']
    assert metrics['l1_values:cost'] == metrics['l2_values:cost'] == 4.
    assert not loss.requires_grad


@pytest.mark.parametrize('values,better', [(((2., 1.), (1., 2.)), '0'),
    (((1., 2.), (2., 1.)), '1'), (((2., 2.), (1., 1.)), None),
    (((1., 1.), (1., 1.)), None), (((2., None), (1., 2.)), None)])
def test_ranking_builder_keeps_only_dominating_pairs_of_same_instance(manifest_factory, monkeypatch, values, better):
    from mission_planner.plugins.training.graph_transformer.data import episodes
    from mission_planner.plugins.training.graph_transformer.metrics.label_sources import (
        episode_sources,
        label_groups,
    )
    planner, make = manifest_factory
    _, teachers = make(splits=('train',), unused=False)
    def record(context, row):
        item = deepcopy(read_json(context, row['reference']))
        gain, cost = values[int(item['episode_id'][-1])]
        item['objective_directions'] = {'objective:gain': 'max', 'objective:cost': 'min'}
        item['objective_definitions'] = {name: {'source': 'planning', 'metric': name, 'unit': '1', 'direction': direction}
                                         for name, direction in item['objective_directions'].items()}
        item['metrics']['objective:gain'] = gain
        if cost is not None: item['metrics']['objective:cost'] = cost
        item['label_sources'] = episode_sources(item); item.update(label_groups(item))
        return item
    monkeypatch.setattr(episodes, 'episode_record', record)
    dataset = planner.build_dataset(teachers, max_pairs_per_instance=4)
    pairs = list(iter_records(planner, by_role(dataset, 'ranking-index')))
    assert len(pairs) == (better is not None)
    if better is not None:
        assert pairs[0]['better_id'].endswith('-' + better)
        assert pairs[0]['split'] == 'train' and pairs[0]['instance_id'] == 'base0'
