"""Training §51: настоящий MSB/L1 runtime, буквальные proposals/ask/tell/L3/L4."""

from copy import deepcopy

import pytest
from msb_arch.errors import HandlerError

from planner.domain import (
    DynamicConstraintFeedback,
    ScienceEvaluation,
    SyntheticDataset,
    TwinRunResult,
)
from planner.domain.plans import schedule_hash
from planner.plugins.scheduler.checker import check_schedule
from planner.plugins.scheduler.optimization.learned import LearnedScheduler
from planner.plugins.training.graph_transformer.evaluation.benchmark import evaluate_plan
from planner.plugins.training.graph_transformer.inference import engine as inference

from tests.planner.training.graph_transformer.environment.test_training_runtime_contract import runtime_fixture
from tests.planner.training.graph_transformer.inference.test_training_outer_fallback import outer_fixture


def install_loop(data, monkeypatch, *, science=True, always_fail=False):
    """L3 требует ровно 2 s вместо предложенного 1 s; это заданный ответ, не физика."""
    data.loop = []
    data.intent.scenario.profile.scheduler = 'learned'
    data.intent.scenario.profile.observation = 'fixture-observation' if science else ''
    data.intent.scenario.profile.science = 'fixture-science' if science else ''
    data.intent.scenario.config['objectives'] = [{'name':'score','direction':'max','unit':'1',
        'source':'science' if science else 'execution','metric':'score' if science else 'completed_actions'}]
    data.intent.scenario.config['learned_scheduler'] = {'model_entry': data.entry.name,
        'search': {'mode':'neural_proposal_gds_repair', 'max_repairs':1}}
    data.planner.registry.register(LearnedScheduler(data.planner))

    class Solver(data.solver):
        def plan(self, candidate):
            plan = super().plan(candidate)
            start = candidate.decisions.get('preferred_starts_s', {}).get('z', 0.)
            for index, action in enumerate(plan.actions): action.start_s = start + index
            return check_schedule(plan)

        def repair(self, plan, feedback):
            data.loop.append(('repair', dict(feedback.realized_durations)))
            result = super().repair(plan, feedback)
            for index, action in enumerate(result.actions):
                if action.name in feedback.realized_durations:
                    action.duration_s = feedback.realized_durations[action.name]
                    result.goals.get(action.goal_id).duration_s = action.duration_s
                if index: action.start_s = result.actions[index-1].get_end_s()
            return check_schedule(result)

    monkeypatch.setattr(data.adapter, 'runtime_scheduler', lambda planner, scenario, twin=None: Solver(twin))
    monkeypatch.setattr(inference, 'decode_proposals', lambda planner, bundle, intent, graph, config:
        ([{'actions': Solver().plan(intent).actions}], {}))
    monkeypatch.setattr(inference, 'value_prediction', lambda *args, **kwargs: {'metrics':{'objective:score':999.}})
    def simulate(plan, seed):
        data.loop.append(('L3', plan.actions[0].duration_s))
        success = plan.actions[0].duration_s == 2. and not always_fail
        return TwinRunResult(name='literal-execution', schedule=plan.clone(), success=success,
            executed_actions=[action.clone() for action in plan.actions] if success else [],
            feedback=DynamicConstraintFeedback(name='literal-feedback', realized_durations={plan.actions[0].name:2.}))
    def generate(execution, seed):
        assert execution.success
        data.loop.append(('L4-data', execution.schedule.actions[0].start_s))
        return SyntheticDataset(name='literal-data', scenario=execution.schedule.scenario.clone(),
            schedule_hash=schedule_hash(execution.schedule), arrays={'literal_score':10.-execution.schedule.actions[0].start_s})
    def infer(dataset):
        data.loop.append(('L4-science', dataset.arrays['literal_score']))
        return ScienceEvaluation(name='literal-science', metrics={'score':dataset.arrays['literal_score']}, metric_units={'score':'1'})
    data.planner.registry.engines['twin','fixture-twin'].simulate_nominal = simulate
    data.planner.registry.engines['observation','fixture-observation'].generate = generate
    data.planner.registry.engines['science','fixture-science'].infer = infer


@pytest.mark.parametrize('science', [True, False])
def test_feedback_repair_and_optional_l4_return_only_true_objectives(runtime_fixture, monkeypatch, science):
    data = runtime_fixture
    install_loop(data, monkeypatch, science=science)
    before = deepcopy(data.intent.to_dict())
    result = data.planner.evaluate(data.intent, repair_limit=1)
    assert result.feasible and result.twin.success
    assert result.objectives == {'score':10. if science else 2.} and result.objective_units == {'score':'1'}
    assert (result.science is not None) is science
    assert [item[0] for item in data.loop] == ['repair','L3','repair','L3'] + (['L4-data','L4-science'] if science else [])
    assert [item[1] for item in data.loop if item[0]=='L3'] == [1.,2.]
    assert data.loop[2][1] == {'z':2.}
    assert data.intent.to_dict() == before
    assert result.provenance['decision_changes']['entries']
    operations = [row['operation'] for row in data.planner.journal.entries]
    assert ('infer' in operations) is science and ('synthesize' in operations) is science
    outcome = evaluate_plan(data.planner, result.schedule, 42, data.planner.registry.resolve('twin', result.schedule.scenario))
    assert outcome['objectives'] == result.objectives and ('science_ref' in outcome) is science


@pytest.mark.parametrize('limit,expected_calls', [(0,1),(1,2)])
def test_failed_validation_stops_at_budget_without_science_or_objectives(runtime_fixture, monkeypatch, limit, expected_calls):
    data = runtime_fixture
    install_loop(data, monkeypatch, always_fail=True)
    result = data.planner.evaluate(data.intent, repair_limit=limit)
    assert not result.feasible and result.objectives == {} and result.science is None
    assert sum(kind=='L3' for kind,*_ in data.loop) == expected_calls
    assert not any(kind.startswith('L4') for kind,*_ in data.loop)


@pytest.mark.parametrize('value', [True, 1.5, '1', -1, 101, None])
def test_bad_repair_limit_fails_before_planning(runtime_fixture, monkeypatch, value):
    data = runtime_fixture
    install_loop(data, monkeypatch)
    with pytest.raises(HandlerError, match='OPERATION_PARAMETERS_INVALID'):
        data.planner.evaluate(data.intent, repair_limit=value)
    assert data.loop == [] and data.events == []


@pytest.mark.parametrize('change,code', [('observation','1157_SCIENCE_PROFILE_INCOMPLETE'),('science','1157_SCIENCE_PROFILE_INCOMPLETE'),
    ('both','1160_SCIENCE_REQUIRED'),('exposure','0432_EXPOSURE_CONTRACT_MISSING')])
def test_incomplete_or_required_l4_fails_before_physics(runtime_fixture, monkeypatch, change, code):
    data = runtime_fixture
    install_loop(data, monkeypatch)
    if change in ('both','exposure'):
        data.intent.scenario.profile.observation = data.intent.scenario.profile.science = ''
    else: setattr(data.intent.scenario.profile, change, '')
    if change=='exposure': data.intent.scenario.config['objectives'][0].update(source='execution', metric='completed_exposure_s', unit='s')
    with pytest.raises(HandlerError, match=code): data.planner.evaluate(data.intent)
    assert data.loop == [] and data.events == []


def test_science_rejection_has_same_meaning_in_runtime_and_benchmark(runtime_fixture, monkeypatch):
    data = runtime_fixture
    install_loop(data, monkeypatch)
    data.planner.registry.engines['science','fixture-science'].evaluation_status = lambda *args: {'feasibility_reason':'literal-quality-unavailable'}
    result = data.planner.evaluate(data.intent, repair_limit=1)
    assert not result.feasible and result.twin.success and result.science is not None
    outcome = evaluate_plan(data.planner, result.schedule, 42, data.planner.registry.resolve('twin', result.schedule.scenario))
    assert outcome['objectives'] is None and outcome['simulation_success'] is True
    assert outcome['science_ref'] and outcome['science_status']['feasibility_reason']=='literal-quality-unavailable'


def test_benchmark_preserves_instrument_assessment_plugin_and_counted_twin(runtime_fixture, monkeypatch):
    from dataclasses import replace

    from planner.runtime.extensions import AssessmentMode
    from planner.plugins.training.graph_transformer.evaluation.benchmark import CountingTwin
    data = runtime_fixture
    install_loop(data, monkeypatch, science=False)
    calls = []

    def validate(scenario, registry, configuration):
        assert configuration == {'mode': 'laboratory-assessment'}
        assert registry.application_plugins() == data.planner.registry.application_plugins()
        calls.append('validate')

    def run(plan, registry, configuration, **kwargs):
        twin = registry.resolve('twin', plan.scenario)
        calls.append(twin)
        assert twin.simulate_nominal(plan, 42).success
        return {'literal_margin': 4., 'metric_units': {'literal_margin': '1'}, 'samples': []}

    plugin = data.planner.registry.application_plugins()[0]
    data.planner.registry.plugins = (replace(plugin, assessment_modes={
        'laboratory-assessment': AssessmentMode(validate=validate, run=run)}),)
    data.intent.scenario.config['robustness'] = {'configuration': {'mode': 'laboratory-assessment'}}
    data.intent.scenario.config['objectives'] = [
        {'name': 'margin', 'source': 'robustness', 'metric': 'literal_margin', 'unit': '1', 'direction': 'max'}]
    result = data.planner.evaluate(data.intent, repair_limit=1)
    original_twin = data.planner.registry.resolve('twin', data.intent.scenario)
    assert result.feasible and result.objectives == {'margin': 4.} and calls[-1] is original_twin
    counted = CountingTwin(original_twin)
    outcome = evaluate_plan(data.planner, result.schedule, 42, counted)
    assert outcome['objectives'] == result.objectives and outcome['robustness_ref']
    assert counted.calls == 2 and calls[-1] is counted
    # SOAP provides a separate final rollout. Measure it and preserve the cache bypass.
    fresh = []
    def recheck(plan, seed):
        fresh.append(seed)
        return original_twin.simulate_nominal(plan, seed)
    monkeypatch.setattr(original_twin, 'recheck_full_plan', recheck, raising=False)
    assert check_schedule(result.schedule, dynamics=True, twin=counted).status == 'FEASIBLE'
    assert fresh == [result.schedule.scenario.seed] and counted.calls == 3
    assert data.planner.registry.resolve('twin', data.intent.scenario) is original_twin


@pytest.mark.parametrize('science', [True, False])
def test_public_learned_l1_l2_loop_archives_actual_evaluation_not_prediction(outer_fixture, monkeypatch, science):
    from planner.plugins.outer.optimization.learned import LearnedOuterOptimizer
    data = outer_fixture
    install_loop(data, monkeypatch, science=science)
    data.planner.registry.register(LearnedOuterOptimizer(data.planner))
    data.intent.scenario.profile.outer = 'learned'
    result = data.planner.optimize(data.intent, variables=data.variables, generations=2, population=4)
    assert result.results['screening_rounds']==1
    assert result.results['front'] and 4 <= result.results['evaluation_count'] <= 8
    assert all(row['objectives']['score'] != 999. for row in result.results['front'])
    assert all(row['objectives']['score'] == (10. if science else 2.) for row in result.results['front'])
    assert all(row['objective_units'] == {'score':'1'} for row in result.results['front'])
    assert sum(kind=='L3' for kind,*_ in data.loop) == 2*result.results['evaluation_count']
    assert any(kind.startswith('L4') for kind,*_ in data.loop) is science
    # Реальный tell получает измеренный вектор; population/ask заданы fixture.
    assert all(abs(float(value)) != 999. for algorithm in data.algorithms for record in algorithm.told for value in record['F'].flat)

from tests.planner.training.graph_transformer.environment.test_training_runtime_contract import input_factory  # noqa: F401 - pytest fixture dependency
