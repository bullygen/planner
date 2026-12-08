"""Training §3: два заданных действия, literal сеть и solver; без обучения/физики."""

import math

import pytest
import torch

from tests.planner.fixtures.control import ControlInterrupted as JobInterrupted
from planner.domain import (
    DynamicConstraintFeedback,
    ScienceEvaluation,
    SyntheticDataset,
    TwinRunResult,
)
from planner.domain.plans import schedule_hash
from planner.errors import PlannerError
from planner.plugins.training.graph_transformer.inference import engine as inference
from planner.plugins.training.graph_transformer.model.graph import (
    EDGE_FEATURES,
    NODE_FEATURES,
    STATE_FEATURES,
)
from tests.planner.training.graph_transformer.environment.test_training_runtime_contract import runtime_fixture

TEACHER = {'mode': 'teacher_assist', 'teacher_restarts': 2, 'max_repairs': 2,
           'objective_preference': {'objective:score': 1.}}
GUIDED = {'mode': 'neural_guided_search', 'beam_width': 1, 'top_k': 2, 'max_expansions': 8,
          'policy_weight': .1, 'objective_preference': {'objective:score': 1.}}


@pytest.fixture
def policy_fixture(runtime_fixture):
    data = runtime_fixture
    class LiteralModel:
        def __init__(self):
            self.calls, self.encodes, self.damage = [], 0, None

        def encode(self, graph):
            self.encodes += 1
            return torch.zeros((3, 2))

        def __call__(self, graph, states, previous, masks=None, *, encoded=None):
            assert encoded is not None and not torch.is_grad_enabled()
            prefix = previous.tolist()
            self.calls.append((prefix, masks is not None))
            if self.damage == 'exception':
                raise RuntimeError('literal inference error')
            if self.damage == 'cancel':
                raise JobInterrupted('CANCELLED')
            # Первое действие: policy предпочитает z (0.8), value предпочитает a.
            # Уже выбранные действия и EOS намеренно имеют ненулевую вероятность:
            # внешний decoder обязан исключить их независимо от модели.
            row = [math.log(.8), math.log(.2), 0.] if not prefix else [0., 0., 0.]
            if self.damage == 'policy_nan': row[0] = math.nan
            if self.damage == 'positive_logp': row[0] = 1.
            value = 1. if prefix and prefix[0] == 1 else 0.
            if self.damage == 'value_nan': value = math.nan
            output = {'policy_log_probability': torch.tensor([row] * len(states)),
                      'l2_values': torch.tensor([[0., 0., value]] * len(states))}
            if self.damage == 'missing_value': del output['l2_values']
            if self.damage == 'policy_shape': output['policy_log_probability'] = torch.zeros((1, 1))
            if self.damage == 'policy_integer': output['policy_log_probability'] = output['policy_log_probability'].long()
            return output
    normalization = {name: {'mean': [0.] * width, 'scale': [1.] * width} for name, width in
        [('node', len(NODE_FEATURES)), ('edge', len(EDGE_FEATURES)), ('state', 2 * len(STATE_FEATURES))]}
    data.model = LiteralModel()
    data.bundle.model = data.model
    data.bundle.contract.update(normalization=normalization, type_vocabulary=['fixture'],
        target_normalization={'objective:score': {'mean': [10.], 'scale': [2.]}})
    data.bundle.contract['head_label_sources'].update(policy={'trained': True},
        p_structural_feasible={'trained': False}, p_simulation_success={'trained': False})
    return data


@pytest.mark.parametrize('alpha,order,predicted', [(.1, ['a', 'z'], 12.), (.9, ['z', 'a'], 10.)])
def test_value_guided_beam_changes_order_with_explicit_policy_weight(policy_fixture, alpha, order, predicted):
    data = policy_fixture
    proposals, stats = inference.decode_proposals(data.planner, data.bundle, data.intent, data.record['graph'],
                                                 dict(GUIDED, policy_weight=alpha))
    assert len(proposals) == 1
    result = proposals[0]
    assert [action.goal_id for action in result['actions']] == order
    logp = math.log(.2 if order[0] == 'a' else .8)
    assert result['log_probability'] == pytest.approx(logp)
    assert result['predicted_value'] == predicted  # Target denormalization 10 + 2 * output.
    assert result['search_score'] == pytest.approx(alpha * logp / 3 + (1 - alpha) * predicted)
    assert stats['ranking'] == 'value_guided_beam' and stats['expansions'] == 4
    assert stats['value_calls'] == 3 and data.model.encodes == 1
    assert len(data.model.calls) == 6
    assert data.events == []  # Ни solver, ни L3 не используются для прогнозов.


def test_proposal_uses_policy_without_measured_value_or_preferences(policy_fixture):
    data = policy_fixture
    data.bundle.contract['trained_stages'] = ['gds_imitation_pretrain']
    data.model.damage = 'missing_value'
    proposals, stats = inference.decode_proposals(data.planner, data.bundle, data.intent, data.record['graph'],
        {'mode': 'neural_proposal_gds_repair', 'max_expansions': 3})
    assert [a.goal_id for a in proposals[0]['actions']] == ['z', 'a']
    assert stats['value_calls'] == 0 and data.model.encodes == 1


def test_budget_cannot_turn_unfinished_prefix_into_plan(policy_fixture):
    data = policy_fixture
    result = inference.infer_schedule(data.planner, data.entry, data.intent, dict(GUIDED, max_expansions=2), bundle=data.bundle)
    assert result.name == 'ready-42'
    assert data.events == [('plan', 42)]
    assert result.diagnostics['learned']['search']['budget_exhausted']
    assert result.diagnostics['learned']['search']['completed_proposals'] == 0


@pytest.mark.parametrize('damage,reason', [('exception', '0705_MODEL_INFERENCE_FAILED'),
    ('policy_nan', '0712_MODEL_PREDICTION_INVALID'), ('positive_logp', '0712_MODEL_PREDICTION_INVALID'),
    ('value_nan', '0712_MODEL_PREDICTION_INVALID'), ('missing_value', '0712_MODEL_PREDICTION_INVALID'),
    ('policy_shape', '0712_MODEL_PREDICTION_INVALID'), ('policy_integer', '0712_MODEL_PREDICTION_INVALID')])
def test_bad_neural_output_falls_back_before_repair(policy_fixture, damage, reason):
    data = policy_fixture
    data.model.damage = damage
    result = inference.infer_schedule(data.planner, data.entry, data.intent, GUIDED, bundle=data.bundle)
    assert result.name == 'ready-42' and result.status == 'FEASIBLE'
    assert data.events == [('plan', 42)]
    assert result.diagnostics['learned']['fallback'] == {'used': True, 'reason': reason}


def test_model_load_failure_uses_original_solver_without_building_graph(runtime_fixture, monkeypatch):
    data = runtime_fixture
    def broken(*args): raise PlannerError('0722_MODEL_WEIGHTS_MISMATCH', 'literal')
    def forbidden(*args, **kwargs): pytest.fail('Graph must not be built after failed model load')
    monkeypatch.setattr(inference, 'ModelBundle', broken)
    monkeypatch.setattr(inference, 'build_graph', forbidden)
    result = inference.infer_schedule(data.planner, data.entry, data.intent, TEACHER)
    assert result.name == 'ready-42' and data.events == [('plan', 42)]
    assert result.diagnostics['learned']['fallback']['reason'] == '0722_MODEL_WEIGHTS_MISMATCH'


def test_failed_model_tensor_is_released_before_baseline(policy_fixture, monkeypatch):
    import weakref
    data, allocations = policy_fixture, []
    def broken(*args, **kwargs):
        temporary = torch.zeros(1)
        allocations.append(weakref.ref(temporary))
        raise RuntimeError('literal failed forward')
    monkeypatch.setattr(type(data.model), '__call__', broken)
    original = data.solver.plan
    def baseline(engine, intent):
        assert len(allocations) == 1 and allocations[0]() is None
        return original(engine, intent)
    monkeypatch.setattr(data.solver, 'plan', baseline)
    result = inference.infer_schedule(data.planner, data.entry, data.intent, GUIDED, bundle=data.bundle)
    assert result.status == 'FEASIBLE'


@pytest.mark.parametrize('value', [True, '2', 1.5, 0, 100001])
def test_decoder_budget_is_checked_before_encoder(policy_fixture, value):
    data = policy_fixture
    with pytest.raises(PlannerError, match='INFERENCE_BUDGET'):
        inference.decode_proposals(data.planner, data.bundle, data.intent, data.record['graph'], dict(GUIDED, max_expansions=value))
    assert data.model.encodes == 0


@pytest.mark.parametrize('config,reason', [({'policy_weight': None}, '0497_INFERENCE_CONFIG_INVALID'),
    ({'policy_weight': 0.}, '0497_INFERENCE_CONFIG_INVALID'), ({'policy_weight': 1.}, '0497_INFERENCE_CONFIG_INVALID'),
    ({'policy_weight': math.nan}, '0497_INFERENCE_CONFIG_INVALID'), ({'policy_weight': True}, '0497_INFERENCE_CONFIG_INVALID'),
    ({'objective_preference': {}}, '0713_MODEL_PREFERENCE_REQUIRED'),
    ({'objective_preference': {'objective:score': True}}, '0713_MODEL_PREFERENCE_REQUIRED'),
    ({'objective_preference': {'objective:score': math.inf}}, '0713_MODEL_PREFERENCE_REQUIRED')])
def test_guidance_requires_explicit_valid_preference_and_mix(policy_fixture, config, reason):
    data = policy_fixture
    with pytest.raises(PlannerError, match=reason):
        inference.decode_proposals(data.planner, data.bundle, data.intent, data.record['graph'], {**GUIDED, **config})
    assert data.model.encodes == 0 and data.events == []


def test_guidance_cannot_use_untrained_value_head(policy_fixture):
    data = policy_fixture
    data.bundle.contract['head_label_sources']['objective:score']['trained'] = False
    with pytest.raises(PlannerError, match='MODEL_HEAD_UNTRAINED'):
        inference.infer_schedule(data.planner, data.entry, data.intent, GUIDED, bundle=data.bundle)
    assert data.model.encodes == 0 and data.events == []


def test_min_objective_changes_value_order_with_no_implicit_rescaling(policy_fixture):
    data = policy_fixture
    data.intent.scenario.config['objectives'][0]['direction'] = 'min'
    proposals, _ = inference.decode_proposals(data.planner, data.bundle, data.intent, data.record['graph'], GUIDED)
    assert [action.goal_id for action in proposals[0]['actions']] == ['z', 'a']
    assert proposals[0]['predicted_value'] == -10.


def test_completed_beam_buffer_keeps_only_best_without_discarding_eos_rule(policy_fixture):
    data = policy_fixture
    ordinary = data.adapter.hard_mask
    def mask(intent, prefix, **kwargs):
        output = ordinary(intent, prefix, **kwargs)
        output['mask'][-1] = bool(prefix)  # Две literal optional цели: закончить после одной разрешено.
        return output
    data.adapter.hard_mask = mask
    proposals, stats = inference.decode_proposals(data.planner, data.bundle, data.intent, data.record['graph'], GUIDED)
    assert stats['completed_proposals'] == 2 and stats['retained_proposals'] == len(proposals) == 1
    assert [action.goal_id for action in proposals[0]['actions']] == ['a', 'z']
    assert proposals[0]['search_score'] == pytest.approx(.1 * math.log(.2) / 3 + .9 * 12.)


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
        if failure == 'network_error': raise PlannerError('0705_MODEL_INFERENCE_FAILED', 'literal')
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
    assert result.diagnostics['learned']['fallback']['reason'] == '0115_BASELINE_NOT_FEASIBLE'


def test_cancellation_is_not_neural_failure_or_fallback(policy_fixture):
    data = policy_fixture
    data.model.damage = 'cancel'
    with pytest.raises(JobInterrupted):
        inference.infer_schedule(data.planner, data.entry, data.intent, GUIDED, bundle=data.bundle)
    assert data.events == []


def test_solver_error_is_not_swallowed_as_neural_failure(policy_fixture, monkeypatch):
    data = policy_fixture
    def repair(*args): raise RuntimeError('literal solver failure')
    monkeypatch.setattr(data.solver, 'repair', repair)
    with pytest.raises(RuntimeError, match='literal solver failure'):
        inference.infer_schedule(data.planner, data.entry, data.intent, GUIDED, bundle=data.bundle)
    assert data.events == []


@pytest.mark.parametrize('mode', inference.MODES)
@pytest.mark.parametrize('success', [True, False])
def test_all_modes_pass_through_msb_final_twin_before_science(policy_fixture, mode, success):
    """Настоящий MSB evaluate, три L2 режима, готовые L3/L4 исходы неизвестного прибора."""
    from planner.plugins.scheduler.optimization.learned import LearnedScheduler
    data = policy_fixture
    planner = data.planner
    planner.registry.register(LearnedScheduler(planner))
    data.intent.scenario.profile.scheduler = 'learned'
    data.intent.scenario.profile.observation = 'fixture-observation'
    data.intent.scenario.profile.science = 'fixture-science'
    data.intent.scenario.config['learned_scheduler'] = {'model_entry': data.entry.name,
        'search': {**GUIDED, **(TEACHER if mode == 'teacher_assist' else {}), 'mode': mode}}
    pipeline = []
    def simulate(plan, seed):
        pipeline.append('L3')
        assert plan.status == 'FEASIBLE' and plan.diagnostics['learned']['final_validation_required']
        return TwinRunResult(name='literal-twin', schedule=plan.clone(), success=success,
            executed_actions=[action.clone() for action in plan.actions] if success else [],
            feedback=DynamicConstraintFeedback(name='literal-feedback'))
    def generate(execution, seed):
        pipeline.append('L4-data')
        assert execution.success
        return SyntheticDataset(name='literal-data', scenario=execution.schedule.scenario.clone(),
                                schedule_hash=schedule_hash(execution.schedule))
    def science(dataset):
        pipeline.append('L4-science')
        return ScienceEvaluation(name='literal-science', metrics={'score': 7.}, metric_units={'score': '1'})
    planner.registry.engines['twin', 'fixture-twin'].simulate_nominal = simulate
    planner.registry.engines['observation', 'fixture-observation'].generate = generate
    planner.registry.engines['science', 'fixture-science'].infer = science
    result = planner.evaluate(data.intent, repair_limit=0)
    assert result.feasible is success
    assert pipeline == (['L3', 'L4-data', 'L4-science'] if success else ['L3'])
    assert result.objectives == ({'score': 7.} if success else {})
    assert result.twin is not None and result.twin.success is success

from tests.planner.training.graph_transformer.data.test_dataset_manifest import manifest_factory  # noqa: F401 - pytest fixture dependency
from tests.planner.training.graph_transformer.data.test_training_instance_contract import input_factory  # noqa: F401 - pytest fixture dependency


def test_training_snapshot_cannot_propose_for_a_production_intent(runtime_fixture):
    from planner.plugins.training.graph_transformer.workflow.operations import Propose
    intent=runtime_fixture.intent.clone()
    intent.scenario.sandbox=False
    with pytest.raises(PlannerError,match='MODEL_NOT_APPROVED'):
        Propose._propose_experimentintent(None,intent,{'training_run':'candidate','configuration':{}})
    intent.scenario.sandbox=True
    with pytest.raises(PlannerError,match='INFERENCE_REQUEST_INVALID'):
        Propose._propose_experimentintent(None,intent,{'training_run':'candidate','model_entry':'approved','configuration':{}})
