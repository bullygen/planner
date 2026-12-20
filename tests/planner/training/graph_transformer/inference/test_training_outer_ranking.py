"""Training §29: заданные offspring/метрики, без модели, обучения и физики."""

import json

import pytest

from planner.errors import PlannerError
from planner.plugins.outer.optimization import learned, nsga
from planner.plugins.training.graph_transformer.evaluation import outer_benchmark
from planner.plugins.training.graph_transformer.inference import engine as inference
from tests.fixtures.benchmark import DEFINITIONS, configuration
from tests.planner.training.graph_transformer.inference.test_training_outer_fallback import outer_fixture


def two_objectives(data):
    data.intent.snapshot.config['objectives'] = [
        {'name': name, 'source': 'science', 'metric': name, 'direction': direction, 'unit': '1'}
        for name, direction in (('gain', 'max'), ('cost', 'min'))]
    data.bundle.contract['regression_heads'] = ['objective:gain', 'objective:cost']
    data.bundle.contract['head_label_sources'] = {head: {'trained': True} for head in data.bundle.contract['regression_heads']}


def history(data):
    return json.loads((data.directory / 'checkpoint.json').read_text())['history']


def test_predicted_min_max_fronts_select_candidates_but_tell_uses_actual_vector(outer_fixture, monkeypatch):
    data = outer_fixture
    two_objectives(data)
    # Первые fronts: {2,4}, затем {0}, затем {6}; последняя координата минимизируется.
    predictions = [(8., 2.), (2., 8.), (9., 1.), (1., 9.), (10., 3.), (0., 10.), (7., 4.), (6., 5.)]
    roles = []
    def predict(bundle, candidate, plan, graph, **kwargs):
        roles.append(kwargs['role'])
        i = int(candidate.decisions['preferred_starts_s']['z']) - 1
        gain, cost = predictions[i]
        return {'metrics': {'objective:gain': gain, 'objective:cost': cost}}
    monkeypatch.setattr(inference, 'value_prediction', predict)
    result = data.optimize(generations=2)
    row = history(data)[1]
    assert set(row['selected_indices']) == {2, 4, 0, 6}
    assert roles == ['l1_values'] * 8
    assert row['selection']['exploration_count'] == 0
    assert {item['prediction']['metrics']['objective:gain'] for item in row['selection']['screening']} == {p[0] for p in predictions}
    chosen = [row['pool'][i][0] for i in row['selected_indices']]
    told = data.algorithms[0].told[1]
    assert told['X'].tolist() == row['repaired'] == [[v] for v in chosen]
    assert told['F'].tolist() == row['F'] == [[-(10.-v), 10.-v] for v in chosen]
    assert told['G'].tolist() == row['G'] == [[0.]] * len(chosen)
    assert result['evaluation_count'] == 6  # Два ранее оценённых offspring взяты из cache.
    assert all(p['objectives']['gain'] == p['objectives']['cost'] for p in result['front'])
    assert result['candidate_selector']['predictions_are_physical_labels'] is False
    path = data.directory / 'checkpoint.json'
    saved = json.loads(path.read_text())
    saved['history'][1].pop('pool')
    path.write_text(json.dumps(saved))
    with pytest.raises(PlannerError, match='CHECKPOINT_MISMATCH'):
        data.optimize(generations=2)


def test_crowding_retains_extreme_predictions_on_a_tradeoff_front(outer_fixture, monkeypatch):
    data = outer_fixture
    two_objectives(data)
    def predict(bundle, candidate, plan, graph, **kwargs):
        value = candidate.decisions['preferred_starts_s']['z']
        return {'metrics': {'objective:gain': value, 'objective:cost': value}}
    monkeypatch.setattr(inference, 'value_prediction', predict)
    data.optimize(generations=2)
    selected = history(data)[1]['selected_indices']
    assert len(set(selected)) == 4 and {0, 7} <= set(selected)


def test_full_exploration_is_seed_reproducible_and_independent_of_ranking(outer_fixture, monkeypatch):
    data = outer_fixture
    data.intent.snapshot.config['learned_outer']['exploration_fraction'] = 1.
    selected = []
    for sign in (1., -1.):
        data.directory = data.directory.parent / ('positive' if sign > 0 else 'negative')
        monkeypatch.setattr(inference, 'value_prediction', lambda bundle, candidate, *args, **kwargs:
            {'metrics': {'objective:score': sign * candidate.decisions['preferred_starts_s']['z']}})
        data.optimize(generations=2)
        row = history(data)[1]
        assert row['selection']['exploration_count'] == 4
        assert len(set(row['selected_indices'])) == 4
        selected.append(row['selected_indices'])
    assert selected[0] == selected[1]


BAD_OPTIONS = [
    ('offspring_multiplier', None), ('offspring_multiplier', True), ('offspring_multiplier', 2.5),
    ('offspring_multiplier', '2'), ('offspring_multiplier', 0), ('offspring_multiplier', 33),
    ('exploration_fraction', None), ('exploration_fraction', True), ('exploration_fraction', '0.5'),
    ('exploration_fraction', -.1), ('exploration_fraction', 1.1), ('exploration_fraction', float('nan')),
    ('ood_range_tolerance', True), ('ood_range_tolerance', '0'), ('ood_range_tolerance', -.1),
    ('ood_range_tolerance', float('inf')), ('ood_range_tolerance', float('nan')),
]


@pytest.mark.parametrize('field,value', BAD_OPTIONS)
def test_invalid_screening_fails_before_weights_search_or_directory(outer_fixture, monkeypatch, field, value):
    data = outer_fixture
    options = data.intent.snapshot.config['learned_outer']
    if value is None: del options[field]
    else: options[field] = value
    def forbidden(*args): pytest.fail('Invalid configuration reached model allocation')
    monkeypatch.setattr(inference, 'ModelBundle', forbidden)
    with pytest.raises(PlannerError, match='INFERENCE_CONFIG_INVALID'):
        data.optimize(generations=2)
    assert not data.directory.exists() and not data.algorithms and not data.events and not data.evaluated
    config = configuration()
    config['learned_outer'] = {key: value for key, value in options.items() if key != 'model_entry'}
    with pytest.raises(PlannerError, match='BENCHMARK_CONFIG_INVALID'):
        outer_benchmark.validate_configuration(config, DEFINITIONS)


# Both providers call nsga.validate_budgets before allocating weights or search state.
@pytest.mark.parametrize('field,value,neural', [
    ('generations', True, False), ('generations', 1.5, True), ('generations', '2', False), ('generations', 0, True),
    ('population', 4.5, False), ('population', '4', True), ('population', True, True), ('population', 3, False),
])
def test_invalid_search_sizes_fail_before_any_work(outer_fixture, monkeypatch, field, value, neural):
    data = outer_fixture
    def forbidden(*args): pytest.fail('Invalid budget reached model allocation')
    monkeypatch.setattr(inference, 'ModelBundle', forbidden)
    engine = learned.LearnedOuterOptimizer(data.planner.engine_context) if neural else nsga.OuterOptimizer(version_provider=lambda: {})
    kwargs = {'generations': 2, 'population': 4, field: value}
    with pytest.raises(PlannerError, match='OPTIMIZER_CONFIG'):
        engine.optimize(data.intent, data.variables, data.evaluate, data.directory, **kwargs)
    assert not data.directory.exists() and not data.algorithms and not data.events and not data.evaluated


@pytest.mark.parametrize('field,value', [('offspring_multiplier', 1), ('exploration_fraction', 1.)])
def test_no_screening_modes_are_runtime_only_and_cannot_prove_benchmark_gain(field, value):
    config = configuration()
    config['learned_outer'][field] = value
    learned.validate_learned_configuration(config['learned_outer'])
    with pytest.raises(PlannerError, match='BENCHMARK_CONFIG_INVALID'):
        outer_benchmark.validate_configuration(config, DEFINITIONS)


@pytest.mark.parametrize('value', [True, 2.5, '2'])
def test_generic_selector_also_requires_integral_pool_size(outer_fixture, value):
    data = outer_fixture
    with pytest.raises(PlannerError, match='OPTIMIZER_CONFIG'):
        nsga.OuterOptimizer(version_provider=lambda: {}).optimize(data.intent, data.variables,
            data.evaluate, data.directory, generations=2, population=4,
            candidate_selector=lambda *args: pytest.fail('Invalid pool reached selector'), offspring_multiplier=value)
    assert not data.directory.exists() and not data.algorithms

from tests.planner.training.graph_transformer.environment.test_training_runtime_contract import runtime_fixture  # noqa: F401 - pytest fixture dependency
