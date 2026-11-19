"""Training §5: аналитические запреты на двух действиях; без физики/solver/обучения."""

import pytest
from planner.plugins.training.graph_transformer.inference import engine as inference
from tests.app.training.graph_transformer.inference.test_training_inference_modes import GUIDED, TEACHER, policy_fixture


@pytest.mark.parametrize('mode', inference.MODES)
def test_measured_dynamic_feedback_reaches_external_repair_before_final_validation(policy_fixture, monkeypatch, mode):
    from planner.domain import (
        DynamicConstraintFeedback,
        ScienceEvaluation,
        SyntheticDataset,
        TwinRunResult,
        Violation,
    )
    from planner.domain.plans import schedule_hash
    from planner.plugins.scheduler.optimization.learned import LearnedScheduler
    data = policy_fixture
    planner = data.planner
    planner.registry.register(LearnedScheduler(planner))
    data.intent.scenario.profile.scheduler = 'learned'
    data.intent.scenario.profile.observation = 'fixture-observation'
    data.intent.scenario.profile.science = 'fixture-science'
    data.intent.scenario.config['learned_scheduler'] = {'model_entry': data.entry.name,
        'search': {**GUIDED, **(TEACHER if mode == 'teacher_assist' else {}), 'mode': mode}}
    feedback = DynamicConstraintFeedback(name='measured-feedback', realized_durations={'z': 2.5},
        resource_profiles=[{'time_s': 1., 'literal_resource': 3.}], suggested_cuts=[{'kind': 'literal-cut', 'goal_id': 'z'}],
        violations=[Violation(name='measured', code='MEASURED_DURATION', message='literal fixture')])
    calls = []
    original = data.solver.repair
    def repair(engine, plan, actual):
        if actual.name == feedback.name:
            calls.append('feedback')
            assert actual.to_dict() == feedback.to_dict()
            plan = plan.clone()
            next(a for a in plan.actions if a.goal_id == 'z').duration_s = actual.realized_durations['z']
        return original(engine, plan, actual)
    monkeypatch.setattr(data.solver, 'repair', repair)
    def simulate(plan, seed):
        calls.append('L3')
        passed = calls.count('L3') == 2
        if passed: assert next(a for a in plan.actions if a.goal_id == 'z').duration_s == 2.5
        return TwinRunResult(name='literal-twin', schedule=plan.clone(), success=passed,
            executed_actions=[a.clone() for a in plan.actions] if passed else [], feedback=feedback.clone())
    def generate(execution, seed):
        calls.append('L4')
        assert execution.success
        return SyntheticDataset(name='literal-data', scenario=execution.schedule.scenario.clone(),
            schedule_hash=schedule_hash(execution.schedule))
    planner.registry.engines['twin', 'fixture-twin'].simulate_nominal = simulate
    planner.registry.engines['observation', 'fixture-observation'].generate = generate
    planner.registry.engines['science', 'fixture-science'].infer = lambda _: ScienceEvaluation(
        name='literal-science', metrics={'score': 7.}, metric_units={'score': '1'})
    result = planner.evaluate(data.intent, repair_limit=1)
    assert result.feasible and result.objectives == {'score': 7.}
    assert calls == ['L3', 'feedback', 'L3', 'L4']
