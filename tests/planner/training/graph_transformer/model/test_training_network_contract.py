"""Training §§24–26: meta-размеры и несколько заданных tensors, без обучения."""

import math

import pytest
import torch
from torch import nn

from planner.errors import PlannerError
from planner.plugins.training.graph_transformer.model.graph import (
    EDGE_FEATURES,
    NODE_FEATURES,
    STATE_FEATURES,
)
from planner.plugins.training.graph_transformer.model.network import (
    PRODUCTION_ARCHITECTURE,
    PlannerNetwork,
    SparseAttentionLayer,
)
from tests.planner.training.graph_transformer.data.test_training_instance_contract import input_factory


def tiny_model(goals=4, heads=()):
    model = PlannerNetwork({'hidden_size': 32, 'layers': 1, 'attention_heads': 1,
                            'feedforward_size': 32, 'dropout': 0.}, ['fixture'], heads)
    model.requires_grad_(False).eval()
    for value in model.parameters(): value.zero_()
    graph = {'goal_count': goals, 'global_node': goals,
             'nodes': torch.zeros((goals + 1, len(NODE_FEATURES))),
             'types': torch.ones(goals + 1, dtype=torch.long),
             'edges': torch.tensor([[i, i] for i in range(goals + 1)]),
             'edge_features': torch.zeros((goals + 1, len(EDGE_FEATURES))),
             'groups': torch.tensor([i // 2 for i in range(goals)] + [(goals + 1) // 2])}
    return model, graph


def test_production_architecture_is_in_requested_range_without_allocating_weights():
    with torch.device('meta'):
        model = PlannerNetwork(PRODUCTION_ARCHITECTURE, ['fixture', 'global'],
                               ['duration_s', 'objective:science', 'objective:robustness', 'resource:memory'])
    assert 6 <= len(model.layers) <= 8
    assert model.input.out_features == 256
    assert all(layer.heads == 8 for layer in model.layers)
    assert 40_000_000 <= sum(value.numel() for value in model.parameters()) <= 80_000_000
    assert all(value.device.type == 'meta' for value in model.parameters())
    assert isinstance(model.prefix, nn.GRU) and model.l1_value is not model.l2_value


def test_unknown_action_type_fails_before_tensor_allocation(monkeypatch):
    from planner.plugins.training.graph_transformer.model.network import tensor_graph
    def forbidden(*args, **kwargs):
        pytest.fail('Unknown action must not be encoded as another token')
    monkeypatch.setattr(torch, 'tensor', forbidden)
    with pytest.raises(PlannerError, match='MODEL_TYPE_OOD'):
        tensor_graph({'node_types': ['known', 'unknown-action']}, {}, ['known'])


@torch.inference_mode()
def test_sparse_attention_matches_analytical_directed_neighbours_and_edge_bias():
    layer = SparseAttentionLayer(2, 1, 2, 0.).requires_grad_(False).eval()
    layer.norm1 = layer.norm2 = nn.Identity()
    for value in layer.parameters(): value.zero_()
    layer.qkv.weight.copy_(torch.eye(2).repeat(3, 1))
    layer.output.weight.copy_(torch.eye(2))
    layer.edge_bias.weight[0, 0] = 1.
    nodes = torch.tensor([[1., 0.], [0., 2.], [2., 1.]])
    edges = torch.tensor([[0, 0], [1, 0], [1, 1], [2, 1], [2, 2]])
    attributes = torch.zeros((5, len(EDGE_FEATURES)))
    attributes[1, 0] = math.log(4.)
    # Для узла 0 scores = (1/sqrt(2), log(4)); для узла 1 = (4/sqrt(2), 2/sqrt(2)).
    first = math.exp(1 / math.sqrt(2)) / (math.exp(1 / math.sqrt(2)) + 4.)
    second = 1. / (1. + math.exp(-math.sqrt(2)))
    expected = torch.tensor([[1. + first, 2. * (1. - first)],
                             [2. * (1. - second), 3. + second], [4., 2.]])
    torch.testing.assert_close(layer(nodes, edges, attributes), expected)
    order = torch.tensor([4, 1, 3, 0, 2])
    torch.testing.assert_close(layer(nodes, edges[order], attributes[order]), expected)


@torch.inference_mode()
def test_hierarchical_policy_normalizes_groups_and_excludes_actions_and_eos():
    model, graph = tiny_model()
    masks = torch.tensor([[True, True, False, True, False],
                          [False, False, True, True, False],
                          [False, False, False, False, True]])
    output = model(graph, torch.zeros((3, 2 * len(STATE_FEATURES))), torch.tensor([0, 2]), masks)
    probabilities = output['policy_log_probability'].exp()
    # Две доступные группы в первой строке: равные массы групп, не целей.
    expected = torch.tensor([[.25, .25, 0., .5, 0.], [0., 0., .5, .5, 0.], [0., 0., 0., 0., 1.]])
    torch.testing.assert_close(probabilities, expected, rtol=0, atol=0)
    assert torch.isneginf(output['policy_log_probability'][~masks]).all()
    assert not probabilities.requires_grad and all(value.grad is None for value in model.parameters())


@torch.inference_mode()
def test_forbidden_extreme_logit_has_zero_probability():
    model, graph = tiny_model()
    class Fixed(nn.Module):
        def __init__(self, value): super().__init__(); self.value = value
        def forward(self, _): return self.value
    query = torch.zeros((1, 32)); query[0, 0] = math.sqrt(32)
    keys = torch.zeros((5, 32)); keys[2, 0] = 1_000_000.
    model.query, model.key = Fixed(query), Fixed(keys)
    output = model(graph, torch.zeros((1, 2 * len(STATE_FEATURES))), torch.tensor([], dtype=torch.long),
                   torch.tensor([[True, True, False, True, False]]))
    torch.testing.assert_close(output['policy_log_probability'].exp(), torch.tensor([[.25, .25, 0., .5, 0.]]))


@pytest.mark.parametrize('damage', ['empty_row', 'shape', 'not_boolean', 'prefix'])
def test_bad_policy_input_is_rejected_before_encoder(damage, monkeypatch):
    model, graph = tiny_model()
    states, previous = torch.zeros((1, 2 * len(STATE_FEATURES))), torch.tensor([], dtype=torch.long)
    mask = torch.ones((1, 5), dtype=torch.bool)
    if damage == 'empty_row': mask[:] = False
    elif damage == 'shape': mask = mask[:, :4]
    elif damage == 'not_boolean': mask = mask.float()
    else: previous = torch.tensor([0])
    def forbidden(*args, **kwargs): pytest.fail('Malformed policy input reached encoder')
    monkeypatch.setattr(model, 'encode', forbidden)
    with pytest.raises(PlannerError, match='POLICY_MASK_INVALID'):
        model(graph, states, previous, mask)


@torch.inference_mode()
def test_value_only_path_has_independent_vector_heads_and_no_policy():
    heads = ['duration_s', 'objective:science', 'objective:robustness', 'resource:memory']
    model, graph = tiny_model(heads=heads)
    model.l1_value[-1].bias.copy_(torch.tensor([-2., 2., 3., 4., 5., 6.]))
    model.l2_value[-1].bias.copy_(torch.tensor([2., -2., 6., 5., 4., 3.]))
    result = model(graph, torch.zeros((1, 2 * len(STATE_FEATURES))), torch.tensor([], dtype=torch.long))
    assert 'policy_log_probability' not in result
    assert model.regression_heads == heads
    torch.testing.assert_close(result['l1_values'][0], torch.tensor([-2., 2., 3., 4., 5., 6.]))
    torch.testing.assert_close(result['l2_values'][0], torch.tensor([2., -2., 6., 5., 4., 3.]))
    assert result['start_fraction_mean'].shape == result['start_fraction_log_scale'].shape == (4,)


@pytest.mark.parametrize('goals', [0, 1, 5])
@torch.inference_mode()
def test_variable_pointer_size_and_reused_static_encoding(goals, monkeypatch):
    model, graph = tiny_model(goals)
    encoded = model.encode(graph)
    def forbidden(*args, **kwargs): pytest.fail('Static encoder must not be recomputed')
    monkeypatch.setattr(model, 'encode', forbidden)
    output = model(graph, torch.zeros((1, 2 * len(STATE_FEATURES))), torch.tensor([], dtype=torch.long),
                   torch.ones((1, goals + 1), dtype=torch.bool), encoded=encoded)
    assert output['policy_log_probability'].shape == (1, goals + 1)
    torch.testing.assert_close(output['policy_log_probability'].exp().sum(), torch.tensor(1.))


@pytest.mark.parametrize('limit', [4, 6])
def test_beam_search_uses_model_and_external_masks_with_strict_small_budget(input_factory, monkeypatch, limit):
    from types import SimpleNamespace as NS

    from planner.plugins.training.graph_transformer.inference.engine import MODES, decode_proposals
    planner, make = input_factory
    intent, record = make()
    model, _ = tiny_model(goals=2)
    original, calls = model.encode, []
    def encode(graph):
        calls.append('encode')
        return original(graph)
    monkeypatch.setattr(model, 'encode', encode)
    normalization = {name: {'mean': [0.] * width, 'scale': [1.] * width} for name, width in
                     (('node', len(NODE_FEATURES)), ('edge', len(EDGE_FEATURES)), ('state', 2 * len(STATE_FEATURES)))}
    bundle = NS(model=model, contract={'normalization': normalization, 'type_vocabulary': ['fixture'],
                                      'head_label_sources': {'policy': {'trained': True}}})
    proposals, stats = decode_proposals(planner, bundle, intent, record['graph'],
        {'mode': MODES[0], 'beam_width': 2, 'top_k': 2, 'max_expansions': limit})
    assert calls == ['encode'] and stats['expansions'] == limit
    if limit == 4:
        assert proposals == []  # Без выбранного EOS незаконченный prefix не становится планом.
    else:
        ids = tuple(record['graph']['goal_ids'])
        assert {tuple(action.goal_id for action in proposal['actions']) for proposal in proposals} == {ids, ids[::-1]}
        assert all(proposal['log_probability'] == pytest.approx(-math.log(2.)) for proposal in proposals)
    assert all(parameter.grad is None for parameter in model.parameters())

from tests.planner.training.graph_transformer.data.test_dataset_manifest import manifest_factory  # noqa: F401 - pytest fixture dependency
