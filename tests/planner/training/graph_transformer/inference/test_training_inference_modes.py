"""Training §3: два заданных действия, literal сеть и solver; без обучения/физики."""

import math

import pytest
from planner.domain.plans import schedule_hash
from planner.errors import PlannerError
from planner.plugins.training.graph_transformer.inference import engine as inference
from tests.planner.training.graph_transformer.environment.test_training_runtime_contract import runtime_fixture

TEACHER = {'mode': 'teacher_assist', 'teacher_restarts': 2, 'max_repairs': 2,
           'objective_preference': {'objective:score': 1.}}


def test_model_load_failure_uses_original_solver_without_building_graph(runtime_fixture, monkeypatch):
    data = runtime_fixture
    def broken(*args): raise PlannerError('MODEL_WEIGHTS_MISMATCH', 'literal')
    def forbidden(*args, **kwargs): pytest.fail('Graph must not be built after failed model load')
    monkeypatch.setattr(inference, 'ModelBundle', broken)
    monkeypatch.setattr(inference, 'build_graph', forbidden)
    result = inference.infer_schedule(data.planner, data.entry, data.intent, TEACHER)
    assert result.name == 'ready-42' and data.events == [('plan', 42)]
    assert result.diagnostics['learned']['fallback']['reason'] == 'MODEL_WEIGHTS_MISMATCH'


@pytest.mark.parametrize('failure', ['bad_variants', 'nan', 'network_error'])
def test_teacher_assist_returns_exact_cached_baseline_on_failure(runtime_fixture, monkeypatch, failure):
    data = runtime_fixture
    saved = []
    original = data.solver.plan
    def plan(engine, candidate):
        result = original(engine, candidate)
        if candidate.seed == 42: saved.append((result, schedule_hash(result)))
        return result
    monkeypatch.setattr(data.solver, 'plan', plan)
    def prediction(bundle, intent, plan, graph, **kwargs):
        assert saved and data.events[0] == ('plan', 42)
        if failure == 'network_error': raise PlannerError('MODEL_INFERENCE_FAILED', 'literal')
        return {'metrics': {'objective:score': math.nan if failure == 'nan' else float(plan.name.rsplit('-', 1)[-1])}}
    monkeypatch.setattr(inference, 'value_prediction', prediction)
    data.repair_success = False
    result = inference.infer_schedule(data.planner, data.entry, data.intent, TEACHER, bundle=data.bundle)
    assert result is saved[0][0] and schedule_hash(result) == saved[0][1]
    assert data.events.count(('plan', 42)) == 1
    assert result.status == 'FEASIBLE' and result.checked_hash == schedule_hash(result)
    assert result.diagnostics['learned']['baseline']['retained']
    assert result.diagnostics['learned']['fallback']['used']
    assert result.diagnostics['learned']['repair_calls'] == (2 if failure == 'bad_variants' else 0)


def test_baseline_wins_value_ranking_without_repair(runtime_fixture, monkeypatch):
    data = runtime_fixture
    monkeypatch.setattr(inference, 'value_prediction', lambda bundle, intent, plan, graph, **kwargs:
        {'metrics': {'objective:score': -float(plan.name.rsplit('-', 1)[-1])}})
    result = inference.infer_schedule(data.planner, data.entry, data.intent, TEACHER, bundle=data.bundle)
    assert result.name == 'ready-42'
    assert result.diagnostics['learned']['repair_calls'] == 0
    assert not result.diagnostics['learned']['fallback']['used']


def test_teacher_repairs_only_best_variants_within_budget(runtime_fixture):
    data = runtime_fixture
    data.repair_success = False
    result = inference.infer_schedule(data.planner, data.entry, data.intent,
        dict(TEACHER, teacher_restarts=4, max_repairs=2), bundle=data.bundle)
    assert [event for event in data.events if event[0] == 'repair'] == [('repair', 'ready-46'), ('repair', 'ready-45')]
    assert result.name == 'ready-42' and result.status == 'FEASIBLE'
    assert len(result.diagnostics['learned']['predictions']) == 5


@pytest.mark.parametrize('value', [True, '2', .5, 0, 101])
def test_teacher_restart_budget_is_validated_before_baseline(runtime_fixture, value):
    data = runtime_fixture
    with pytest.raises(PlannerError, match='INFERENCE_BUDGET'):
        inference.infer_schedule(data.planner, data.entry, data.intent, dict(TEACHER, teacher_restarts=value), bundle=data.bundle)
    assert data.events == []


def test_infeasible_baseline_does_not_start_neural_assistance(runtime_fixture, monkeypatch):
    data = runtime_fixture
    original = data.solver.plan
    def plan(engine, intent):
        result = original(engine, intent); result.status = 'INFEASIBLE'; return result
    monkeypatch.setattr(data.solver, 'plan', plan)
    result = inference.infer_schedule(data.planner, data.entry, data.intent, TEACHER, bundle=data.bundle)
    assert result.status == 'INFEASIBLE' and data.events == [('plan', 42)]
    assert result.diagnostics['learned']['fallback']['reason'] == 'BASELINE_NOT_FEASIBLE'
