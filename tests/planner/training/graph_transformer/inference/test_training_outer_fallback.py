"""Training §37: заданные ask/tell и прогнозы, без поиска, обучения и физики."""

import json
from copy import deepcopy

import numpy as np
import pytest

from tests.planner.fixtures.control import ControlInterrupted as JobInterrupted
from planner.domain import Action, PlanEvaluation, ScheduleCandidate
from planner.domain.plans import schedule_hash
from planner.errors import PlannerError
from planner.plugins.outer.optimization import learned, nsga
from planner.plugins.training.graph_transformer.inference import engine as inference

from tests.planner.training.graph_transformer.environment.test_training_runtime_contract import runtime_fixture


@pytest.fixture
def outer_fixture(runtime_fixture, monkeypatch, tmp_path):
    """Алгоритм выдаёт буквальную таблицу; evaluator возвращает заданную метрику."""
    data = runtime_fixture
    data.intent.snapshot.config['learned_outer'] = {
        'model_entry': data.entry.name, 'offspring_multiplier': 2, 'exploration_fraction': 0.}
    data.intent.snapshot.horizon_s = 30.
    data.variables = [{'kind': 'preferred_start', 'goal_id': 'z', 'bounds': [0., 20.]}]
    data.algorithms, data.evaluated = [], []
    data.directory = tmp_path / 'search'

    class Population:
        def __init__(self, values): self.values = values
        def __len__(self): return len(self.values['X'])
        def get(self, name): return self.values[name]
        def set(self, name, value): self.values[name] = value
        def __getitem__(self, indices): return Population({k: v[indices] for k, v in self.values.items()})

    class ScriptedAlgorithm:
        def __init__(self, *, pop_size, n_offsprings, ref_dirs=None):
            self.pop_size, self.n_offsprings = pop_size, n_offsprings
            self.generation, self.sizes, self.told = 0, [], []
            data.algorithms.append(self)
        def setup(self, problem, *, seed, termination): self.limit = termination[1]
        def has_next(self): return self.generation < self.limit
        def ask(self):
            size = self.n_offsprings if self.generation else self.pop_size
            self.sizes.append(size)
            return Population({'X': np.arange(self.generation, self.generation + size, dtype=float).reshape(-1, 1)})
        def tell(self, *, infills):
            self.told.append(deepcopy(infills.values))
            self.generation += 1

    monkeypatch.setattr(nsga, 'GA', ScriptedAlgorithm)
    monkeypatch.setattr(nsga, 'NSGA2', ScriptedAlgorithm)
    monkeypatch.setattr(nsga, 'NSGA3', ScriptedAlgorithm)
    monkeypatch.setattr(nsga, 'get_reference_directions', lambda kind, objectives, population, **k: np.ones((population, objectives)))
    monkeypatch.setattr(data.planner.engine_context, 'software_manifest', lambda: {'fixture': 'literal'})

    def evaluate(candidate):
        start = candidate.decisions['preferred_starts_s']['z']
        data.evaluated.append(start)
        plan = ScheduleCandidate(name='literal-' + str(start), snapshot=candidate.snapshot.clone(),
            goals=candidate.goals.clone(), status='FEASIBLE', actions=[
                Action(name=g.name, goal_id=g.name, kind=g.kind, target_id=g.target_id,
                       start_s=start if g.name == 'z' else 21., duration_s=g.duration_s)
                for g in candidate.goals.get_items()])
        plan.checked_hash = schedule_hash(plan)
        return PlanEvaluation(name='literal-evaluation', schedule=plan, feasible=True,
            objectives={spec['name']: 10. - start for spec in candidate.snapshot.config['objectives']},
            objective_units={spec['name']: '1' for spec in candidate.snapshot.config['objectives']})

    data.evaluate = evaluate
    data.optimize = lambda **kwargs: learned.LearnedOuterOptimizer(data.planner.engine_context).optimize(
        data.intent, data.variables, data.evaluate, data.directory, population=4, **kwargs)
    return data


@pytest.mark.parametrize('damage,reason', [
    ('exception', '0705_MODEL_INFERENCE_FAILED'), ('nan', '0712_MODEL_PREDICTION_INVALID'),
    ('missing', '0712_MODEL_PREDICTION_INVALID'), ('boolean', '0712_MODEL_PREDICTION_INVALID'),
    ('ood', '0561_L1_CANDIDATE_OOD')])
def test_l1_fallback_preserves_true_archive_budget_and_resume(outer_fixture, monkeypatch, damage, reason):
    data = outer_fixture
    calls = []
    def prediction(*args, **kwargs):
        calls.append(kwargs['role'])
        if len(calls) == 3:
            if damage == 'exception': raise PlannerError('0705_MODEL_INFERENCE_FAILED', 'literal failure')
            value = {'nan': float('nan'), 'missing': None, 'boolean': True}[damage]
            return {'metrics': {} if value is None else {'objective:score': value}}
        return {'metrics': {'objective:score': 999.}}
    monkeypatch.setattr(inference, 'value_prediction', prediction)
    if damage == 'ood':
        ood_calls = []
        def ood(*args, **kwargs):
            ood_calls.append(True)
            return {'detected': len(ood_calls) == 4, 'reasons': ['NODE_FEATURE_RANGE'] if len(ood_calls) == 4 else []}
        data.bundle.ood = ood
    result = data.optimize(generations=3)
    assert result['learned_fallback'] == result['selector_fallback'] == reason
    assert result['screening_rounds'] == 0
    assert data.algorithms[0].sizes == [4, 8, 4]
    assert [len(row['X']) for row in data.algorithms[0].told] == [4, 4, 4]
    assert data.evaluated == [0., 1., 2., 3., 4., 5.]  # Cache reuse, no repeated evaluator.
    assert result['evaluation_count'] == 6 and result['front'][0]['objectives'] == {'score': 10.}
    assert len(calls) == (2 if damage == 'ood' else 3)
    history = json.loads((data.directory / 'checkpoint.json').read_text())['history']
    assert history[1]['selector_fallback'] == reason
    assert history[1]['selected_indices'] == [0, 1, 2, 3]
    assert history[1]['F'] == [[-9.], [-8.], [-7.], [-6.]]
    assert 'selection' not in history[2]
    assert json.loads((data.directory / 'result.json').read_text())['selector_fallback'] == reason
    events = deepcopy(data.events)
    monkeypatch.setattr(inference, 'value_prediction', lambda *a, **k: pytest.fail('Resume must not rerun screening'))
    resumed = data.optimize(generations=4)
    assert data.algorithms[-1].sizes == [4, 8, 4, 4]
    assert data.events == events and data.evaluated == [0., 1., 2., 3., 4., 5., 6.]
    assert resumed['front'] == result['front'] and resumed['learned_fallback'] == reason
    assert resumed['screening_rounds'] == 0


def test_later_failure_keeps_successful_screening_and_its_checkpoint(outer_fixture, monkeypatch):
    data = outer_fixture
    calls = []
    def prediction(*args, **kwargs):
        calls.append(True)
        if len(calls) == 9: raise PlannerError('0712_MODEL_PREDICTION_INVALID', 'literal')
        return {'metrics': {'objective:score': float(len(calls))}}
    monkeypatch.setattr(inference, 'value_prediction', prediction)
    result = data.optimize(generations=4)
    assert result['screening_rounds'] == 1 and result['learned_fallback'] == '0712_MODEL_PREDICTION_INVALID'
    assert data.algorithms[0].sizes == [4, 8, 8, 4] and len(calls) == 9
    history = json.loads((data.directory / 'checkpoint.json').read_text())['history']
    assert history[1]['selected_indices'] == [7, 6, 5, 4]
    assert not history[1].get('selector_fallback') and history[2]['selector_fallback']
    assert max(p['objectives']['score'] for p in result['front']) == 10.
    data.optimize(generations=4)
    assert len(calls) == 9 and data.algorithms[-1].sizes == [4, 8, 8, 4]


def test_l1_predictions_cannot_replace_rejected_physical_evaluations(outer_fixture, monkeypatch):
    """§31: отобраны высокие predictions, но заданный внешний evaluator их отвергает."""
    data = outer_fixture
    def prediction(bundle, intent, plan, graph, **kwargs):
        return {'metrics': {'objective:score': 1000. + intent.decisions['preferred_starts_s']['z']}}
    monkeypatch.setattr(inference, 'value_prediction', prediction)
    original = data.evaluate
    def evaluate(candidate):
        result = original(candidate)
        if candidate.decisions['preferred_starts_s']['z'] > 4.:
            result.feasible = False
            result.objectives = {}
        return result
    data.evaluate = evaluate
    result = data.optimize(generations=2)
    assert result['screening_rounds'] == 1 and result['learned_fallback'] is None
    assert data.evaluated == [0., 1., 2., 3., 8., 7., 6., 5.]
    assert result['evaluation_count'] == 8 and result['feasible_count'] == 4
    assert result['front'][0]['objectives'] == {'score': 10.}
    assert data.algorithms[0].told[1]['G'].tolist() == [[1.]] * 4
    assert data.algorithms[0].told[1]['F'].tolist() == [[0.]] * 4  # Excluded by G, not a fabricated science label.


@pytest.mark.parametrize('n_objectives', [2, 4])
def test_multiobjective_branches_preserve_fallback_replay(outer_fixture, monkeypatch, n_objectives):
    data = outer_fixture
    names = ['score', *['metric-' + str(i) for i in range(n_objectives - 1)]]
    data.intent.snapshot.config['objectives'] = [
        {'name': name, 'source': 'science', 'metric': name, 'unit': '1', 'direction': 'min' if i % 2 else 'max'}
        for i, name in enumerate(names)]
    data.bundle.contract['regression_heads'] = ['objective:' + name for name in names]
    data.bundle.contract['head_label_sources'] = {head: {'trained': True} for head in data.bundle.contract['regression_heads']}
    def broken(*a, **k): raise PlannerError('0705_MODEL_INFERENCE_FAILED', 'literal')
    monkeypatch.setattr(inference, 'value_prediction', broken)
    result = data.optimize(generations=3)
    assert result['learned_fallback'] == '0705_MODEL_INFERENCE_FAILED'
    assert data.algorithms[0].sizes == [4, 8, 4]
    assert data.algorithms[0].told[1]['F'][0].tolist() == [-9. if i % 2 == 0 else 9. for i in range(n_objectives)]
    calls = deepcopy(data.events)
    assert data.optimize(generations=3) == result
    assert data.events == calls and data.algorithms[-1].sizes == [4, 8, 4]


@pytest.mark.parametrize('damage', ['load_runtime', 'load_contract', 'input_ood', 'missing_label_source'])
def test_early_failure_uses_only_classical_pool_and_no_teacher(outer_fixture, monkeypatch, damage):
    data = outer_fixture
    if damage == 'missing_label_source':
        data.bundle.contract['head_label_sources'].clear()
        reason = '0565_L1_OBJECTIVE_HEAD_NOT_TRAINED'
    elif damage == 'input_ood':
        data.bundle.ood = lambda *a, **k: {'detected': True, 'reasons': ['0319_DOMAIN_VERSION_MISMATCH']}
        reason = '0562_L1_INPUT_OOD'
    else:
        reason = '0705_MODEL_INFERENCE_FAILED' if damage == 'load_runtime' else '0698_MODEL_CONTRACT_INVALID'
        def broken(*args):
            if damage == 'load_runtime': raise RuntimeError('literal checkpoint failure')
            raise PlannerError(reason, 'literal')
        monkeypatch.setattr(inference, 'ModelBundle', broken)
    result = data.optimize(generations=3)
    assert result['learned_fallback'] == reason and result['candidate_selector'] is None
    assert data.algorithms[0].sizes == [4, 4, 4] and data.events == []
    assert data.evaluated == [0., 1., 2., 3., 4., 5.]


@pytest.mark.parametrize('stage', ['teacher', 'prediction', 'load'])
def test_cancellation_and_non_model_errors_are_not_hidden(outer_fixture, monkeypatch, stage):
    data = outer_fixture
    error = JobInterrupted('CANCELLED') if stage == 'prediction' else PlannerError('LITERAL_SOLVER_ERROR', 'literal')
    def broken(*args, **kwargs): raise error
    from planner.plugins.outer.optimization import learned_selection
    module, name = (learned_selection, 'prepare_teacher') if stage == 'teacher' else (
        inference, 'value_prediction' if stage == 'prediction' else 'ModelBundle')
    monkeypatch.setattr(module, name, broken)
    with pytest.raises(type(error)) as caught:
        data.optimize(generations=3)
    assert caught.value is error
    assert data.evaluated == ([] if stage == 'load' else [0., 1., 2., 3.])
    assert not (data.directory / 'result.json').exists()


@pytest.mark.parametrize('stage', ['load', 'prediction'])
def test_error_tensor_is_released_before_classical_evaluation(outer_fixture, monkeypatch, stage):
    import weakref

    import torch
    data, allocations = outer_fixture, []
    def broken(*args, **kwargs):
        temporary = torch.zeros(1)
        allocations.append(weakref.ref(temporary))
        raise PlannerError('0705_MODEL_INFERENCE_FAILED', 'literal')
    monkeypatch.setattr(inference, 'ModelBundle' if stage == 'load' else 'value_prediction', broken)
    original = data.evaluate
    def evaluate(candidate):
        assert all(ref() is None for ref in allocations)
        return original(candidate)
    data.evaluate = evaluate
    assert data.optimize(generations=3)['learned_fallback'] == '0705_MODEL_INFERENCE_FAILED'
    assert allocations and all(ref() is None for ref in allocations)


@pytest.mark.parametrize('details', [None, {}, {'fallback_reason': ''}, {'fallback_reason': 7}])
def test_generic_selector_cannot_disable_itself_without_reason(outer_fixture, details):
    data = outer_fixture
    with pytest.raises(PlannerError, match='OUTER_SELECTION_INVALID'):
        nsga.OuterOptimizer(version_provider=lambda: {}, decision_handlers={}).optimize(
            data.intent, data.variables, data.evaluate, data.directory, generations=2, population=4,
            candidate_selector=lambda *args: (None, details), selector_contract={'fixture': True}, offspring_multiplier=2)
    assert data.evaluated == [0., 1., 2., 3.]


@pytest.mark.parametrize('field,values,code', [
    ('node', [[float('nan')]], 'NONFINITE'), ('edge', [[float('inf')]], 'NONFINITE'),
    ('node', [[-float('inf')]], 'NONFINITE'),
    ('node', [], 'SHAPE'), ('edge', [], 'SHAPE'),
    ('node', [[0., 0.]], 'SHAPE'), ('edge', [[0., 0.]], 'SHAPE'),
])
def test_ood_invalid_features_cannot_report_zero_distance(field, values, code):
    bundle = object.__new__(inference.ModelBundle)
    bundle.contract = {'supported_domains': ['laboratory'], 'input_schema': 'literal',
        'domain_versions': {'model_schema': 'v1'}, 'type_vocabulary': ['goal'], 'constraint_types': [],
        'normalization': {kind: {'minimum': [0.], 'maximum': [1.], 'scale': [1.]} for kind in ('node', 'edge')}}
    graph = {'domain': 'laboratory', 'schema': 'literal', 'domain_version': 'v1', 'node_types': ['goal'],
             'constraint_types': [], 'node_features': [[0.]], 'edge_features': [[0.]], 'goal_ids': ['goal']}
    from planner.plugins.training.graph_transformer.inference.graph_size_ood import (
        add_graph,
        empty_ranges,
    )
    bundle.contract['validation_graph_size'] = empty_ranges()
    add_graph(bundle.contract['validation_graph_size'], graph)
    assert bundle.ood(graph)['score'] == 0. and not bundle.ood(graph)['detected']
    graph[field + '_features'] = values
    result = bundle.ood(graph)
    assert result['detected'] and result['score'] is None
    expected = ('0480_GRAPH_SIZE_INVALID' if field == 'node' else 'EDGES_COUNT_OUTSIDE_VALIDATION') if not values else field.upper() + '_FEATURE_' + code
    assert result['reasons'] == [expected]
    json.dumps(result, allow_nan=False)


def test_missing_l1_entry_is_a_public_input_error(outer_fixture):
    data = outer_fixture
    del data.intent.snapshot.config['learned_outer']['model_entry']
    with pytest.raises(PlannerError, match='MODEL_ENTRY_REQUIRED'):
        data.optimize(generations=1)
    assert not data.evaluated
