"""Training §37: literal графы и индексы, без encoder/обучения/solver/симуляции."""

import pytest

from planner.errors import PlannerError
from planner.plugins.training.graph_transformer.inference.engine import ModelBundle
from planner.plugins.training.graph_transformer.inference.graph_size_ood import (
    add_graph,
    assess_graph_size,
    empty_ranges,
    validate_ranges,
)
from tests.planner.training.graph_transformer.data.test_dataset_manifest import manifest_factory

from tests.planner.training.graph_transformer.environment.test_training_runtime_contract import runtime_fixture
from tests.planner.training.graph_transformer.model.test_model_contract import registry_fixture


def graph(*, nodes=3, edges=4, goals=2, scenario='laboratory'):
    """Нули — заданные признаки; размеры малы и заданы каждым assertion."""
    return {'scenario': scenario, 'schema': 'literal', 'domain_version': 'v1',
            'node_features': [[0.] for _ in range(nodes)], 'edge_features': [[0.] for _ in range(edges)],
            'node_types': ['goal'] * nodes, 'goal_ids': [str(i) for i in range(goals)], 'constraint_types': []}


def ranges():
    value = empty_ranges()
    add_graph(value, graph())
    add_graph(value, graph(nodes=5, edges=8, goals=4))
    return value


def bundle(reference):
    value = object.__new__(ModelBundle)  # Не грузить веса и не строить сеть.
    value.contract = {'supported_scenarios': ['laboratory'], 'input_schema': 'literal',
        'domain_versions': {'scenario_schema': 'v1'}, 'type_vocabulary': ['goal'], 'constraint_types': [],
        'normalization': {kind: {'minimum': [0.], 'maximum': [1.], 'scale': [1.]} for kind in ('node', 'edge')},
        'validation_graph_size': reference}
    return value


@pytest.mark.parametrize('sizes,reason', [({'nodes': 6}, 'NODES_COUNT_OUTSIDE_VALIDATION'),
    ({'nodes': 2}, 'NODES_COUNT_OUTSIDE_VALIDATION'), ({'edges': 3}, 'EDGES_COUNT_OUTSIDE_VALIDATION'),
    ({'edges': 9}, 'EDGES_COUNT_OUTSIDE_VALIDATION'), ({'goals': 1}, 'GOALS_COUNT_OUTSIDE_VALIDATION'),
    ({'nodes': 5, 'goals': 5}, 'GOALS_COUNT_OUTSIDE_VALIDATION')])
def test_graph_size_ood_does_not_depend_on_in_range_features_or_tolerance(sizes, reason, monkeypatch):
    model = bundle(ranges())
    from planner.plugins.training.graph_transformer.inference import engine as inference
    monkeypatch.setattr(inference.np, 'asarray', lambda *args, **kwargs: pytest.fail('Размер проверяется до массива'))
    result = model.ood(graph(**sizes), range_tolerance=1000.)
    assert result['detected'] and result['reasons'] == [reason]
    assert result['score'] is None and not result['features_checked']
    assert result['graph_size']['status'] == 'outside_validation_range'


def test_inclusive_ranges_are_separate_for_each_scenario():
    value = ranges(); add_graph(value, graph(nodes=100, edges=100, scenario='other'))
    for item in (graph(), graph(nodes=5, edges=8, goals=4)):
        assert not assess_graph_size(item, value)['reasons']
    assert assess_graph_size(graph(nodes=99), value)['reasons'] == ['NODES_COUNT_OUTSIDE_VALIDATION']
    result = assess_graph_size(graph(scenario='unknown'), value)
    assert result['reasons'] == ['1619_VALIDATION_GRAPH_SIZE_MISSING']
    assert value['by_scenario']['laboratory']['instance_count'] == 2


@pytest.mark.parametrize('reference', [None, empty_ranges()])
def test_missing_validation_never_infers_a_range_from_train_features(reference):
    result = bundle(reference).ood(graph())
    assert result['detected'] and result['reasons'] == ['1619_VALIDATION_GRAPH_SIZE_MISSING']
    assert result['graph_size']['reference'] is None


@pytest.mark.parametrize('damage', ['bool', 'reversed', 'negative', 'zero_count', 'one_instance', 'wrong_split', 'unknown_field'])
def test_invalid_contract_range_is_rejected(damage):
    value = ranges(); entry = value['by_scenario']['laboratory']
    if damage == 'bool': entry['nodes']['minimum'] = True
    elif damage == 'reversed': entry['nodes']['minimum'] = 9
    elif damage == 'negative': entry['edges']['minimum'] = -1
    elif damage == 'zero_count': entry['instance_count'] = 0
    elif damage == 'one_instance': entry['instance_count'] = 1
    elif damage == 'wrong_split': value['split'] = 'train'
    else: value['epsilon'] = 10
    with pytest.raises(PlannerError, match='MODEL_CONTRACT_INVALID'):
        validate_ranges(value)


def test_dataset_counts_unique_retained_validation_instances_and_preserves_holdout_on_merge(manifest_factory):
    from planner.plugins.training.graph_transformer.workflow.aggregation import merge_datasets
    planner, make = manifest_factory
    base, _ = make(splits=('train', 'validation', 'test', 'ood_test'), unused=False, validation_attempts=2)
    observed = base.manifest['validation_graph_size']
    assert observed == {'schema': 'validation-graph-size-1.0', 'split': 'validation', 'by_scenario': {
        'laboratory': {'instance_count': 1, 'nodes': {'minimum': 1, 'maximum': 1},
                      'edges': {'minimum': 1, 'maximum': 1}, 'goals': {'minimum': 0, 'maximum': 0}}}}
    assert base.manifest['splits']['validation'] == 2
    assert base.manifest['normalization']['node']['maximum'][0] == 0.  # validation features == 1.
    delta, _ = make(prefix='delta', splits=('train',), unused=False)
    assert delta.manifest['validation_graph_size'] == empty_ranges()
    merged = merge_datasets(planner, base, delta)
    assert merged.manifest['validation_graph_size'] == observed


def test_model_contract_copies_validation_reference_without_aliasing():
    from planner.plugins.training.graph_transformer.model.contracts import (
        build_model_contract,
        validate_model_contract,
    )
    from tests.planner.training.graph_transformer.model.test_model_contract import contract_inputs
    manifest, _, arguments = contract_inputs()
    manifest['validation_graph_size'] = ranges()
    contract = build_model_contract(manifest, **arguments)
    assert contract['validation_graph_size'] == manifest['validation_graph_size']
    contract['validation_graph_size']['by_scenario']['laboratory']['instance_count'] = 4
    assert manifest['validation_graph_size']['by_scenario']['laboratory']['instance_count'] == 2
    contract['validation_graph_size']['by_scenario']['laboratory']['nodes']['minimum'] = True
    with pytest.raises(PlannerError, match='MODEL_CONTRACT_INVALID'):
        validate_model_contract(contract)


def test_registration_rejects_ranges_not_from_original_dataset(registry_fixture):
    from planner.plugins.training.graph_transformer.model.model_artifacts import (
        candidate_from_training,
    )
    planner, make_run = registry_fixture
    run = make_run(lambda contract: contract.update(validation_graph_size=ranges()))
    with pytest.raises(PlannerError, match='MODEL_CONTRACT_MISMATCH'):
        candidate_from_training(planner, run)


@pytest.mark.parametrize('reference', [None, ranges()])
def test_real_detector_routes_l1_and_l2_to_classical_engine_without_model_calls(runtime_fixture, monkeypatch, tmp_path, reference):
    from types import SimpleNamespace as NS

    from planner.plugins.outer.optimization import learned
    from planner.plugins.training.graph_transformer.inference import engine as inference
    from planner.plugins.training.graph_transformer.model import graph as graph_module
    data = runtime_fixture
    model = bundle(reference); model.contract.update(data.bundle.contract)
    observed = graph(nodes=6)
    monkeypatch.setattr(inference, 'build_graph', lambda *args, **kwargs: observed)
    monkeypatch.setattr(graph_module, 'build_graph', lambda *args, **kwargs: observed)
    def forbidden(*args, **kwargs): pytest.fail('OOD не должен вызывать decoder/value model')
    monkeypatch.setattr(inference, 'decode_proposals', forbidden)
    monkeypatch.setattr(inference, 'value_prediction', forbidden)
    plan = inference.infer_schedule(data.planner, data.entry, data.intent, {'mode': 'neural_proposal_gds_repair'}, bundle=model)
    assert data.events == [('plan', 42)]
    assert plan.diagnostics['learned']['fallback']['reason'] == '0851_OUT_OF_DISTRIBUTION'
    expected = '1619_VALIDATION_GRAPH_SIZE_MISSING' if reference is None else 'NODES_COUNT_OUTSIDE_VALIDATION'
    assert plan.diagnostics['learned']['ood']['reasons'] == [expected]
    assert plan.diagnostics['learned']['final_validation_required']
    calls = []
    def optimize(*args, **kwargs):
        calls.append(kwargs)
        assert 'candidate_selector' not in kwargs
        return {'front': []}
    monkeypatch.setattr(learned, 'OuterOptimizer', lambda **kwargs: NS(optimize=optimize))
    data.intent.scenario.config['learned_outer'] = {'model_entry': data.entry.name,
        'offspring_multiplier': 2, 'exploration_fraction': 0.}
    result = learned.LearnedOuterOptimizer(data.planner).optimize(data.intent, [], None, tmp_path, bundle=model)
    assert result['learned_fallback'] == '0562_L1_INPUT_OOD' and len(calls) == 1

from tests.planner.training.graph_transformer.environment.test_training_runtime_contract import input_factory  # noqa: F401 - pytest fixture dependency
