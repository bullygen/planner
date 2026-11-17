"""Training §10: неизвестный прибор, готовые планы и подставные методы без GDS/SOAP."""

from copy import deepcopy
from types import SimpleNamespace as NS

import pytest

from mission_planner.app.extensions import ApplicationPlugin
from mission_planner.domain import (
    Action,
    DynamicConstraintFeedback,
    EngineSpec,
    ModelRegistryEntry,
    ScheduleCandidate,
)
from mission_planner.domain.plans import schedule_hash
from mission_planner.errors import PlannerError
from mission_planner.plugins.training.graph_transformer.environment import runtime
from mission_planner.plugins.training.graph_transformer.environment.teachers import PreparedTeacher
from mission_planner.plugins.training.graph_transformer.evaluation.benchmark import CountingTwin
from mission_planner.plugins.training.graph_transformer.inference import engine as inference
from training.graph_transformer.data.test_dataset_manifest import manifest_factory
from training.graph_transformer.data.test_training_instance_contract import LaboratoryDomain, input_factory


@pytest.fixture
def runtime_fixture(input_factory, monkeypatch):
    planner, make = input_factory
    intent, record = make()
    intent.scenario.sandbox = True
    intent.scenario.config['objectives'] = [{'name': 'score', 'direction': 'max', 'unit': '1', 'source': 'science', 'metric': 'score'}]
    data = NS(planner=planner, intent=intent, record=record, events=[], bindings=[], repair_success=True)
    class Solver:
        def __init__(self, twin=None):
            self.spec = EngineSpec(name='laboratory-baseline', kind='scheduler', plugin_id='laboratory-baseline',
                plugin_version='1.0', implementation_digest='a' * 64, scenarios=['laboratory'])
            self.twin = twin

        def plan(self, candidate):
            data.events.append(('plan', candidate.seed))
            result = ScheduleCandidate(name='ready-' + str(candidate.seed), scenario=candidate.scenario.clone(),
                goals=candidate.goals.clone(), status='FEASIBLE',
                actions=[Action(name=g.name, kind=g.kind, goal_id=g.name, target_id=g.target_id,
                                start_s=float(i), duration_s=g.duration_s) for i, g in enumerate(candidate.goals.get_items())])
            result.checked_hash = schedule_hash(result)
            return result

        def check(self, plan, **kwargs):
            data.events.append(('check', plan.name, kwargs))
            return plan

        def repair(self, plan, feedback):
            data.events.append(('repair', plan.name))
            result = plan.clone()
            result.status = 'FEASIBLE' if data.repair_success else 'INFEASIBLE'
            result.checked_hash = schedule_hash(result) if data.repair_success else None
            return result

    class Domain(LaboratoryDomain):
        def runtime_scheduler(self, context, scenario, *, twin=None):
            assert scenario.scenario == 'laboratory'
            data.bindings.append(twin)
            return Solver(twin)

        def native_calls(self, counted):
            return counted.calls  # Literal test counter, no executable is run.

        def teacher(self, context, candidate, *, restart, physical_checks):
            data.events.append(('teacher', candidate.seed, restart, physical_checks))
            return PreparedTeacher(candidate, Solver(), 'REFERENCE_SOLVER', {'restart': restart},
                                   'physical' if physical_checks else 'structural_only')

    data.adapter, data.solver = Domain(), Solver
    planner.registry.plugins = (ApplicationPlugin(name='laboratory', training_domains={'laboratory': data.adapter}),)
    def forbidden(*args, **kwargs):
        pytest.fail('Unknown instrument must not construct built-in GDS')
    from mission_planner.plugins.scheduler.optimization import gds_adapter
    monkeypatch.setattr(gds_adapter, 'GdsScheduler', forbidden)
    data.bundle = NS(contract={'model_id': 'literal', 'weights_sha256': 'literal', 'trained_stages': ['simulator_value_training'],
        'head_label_sources': {'objective:score': {'trained': True}}, 'regression_heads': ['objective:score']},
        ood=lambda *args, **kwargs: {'detected': False, 'reasons': []})
    monkeypatch.setattr(inference, 'ModelBundle', lambda *args: data.bundle)
    monkeypatch.setattr(inference, 'value_prediction', lambda bundle, source, plan, graph, **kwargs:
        {'metrics': {'objective:score': float(plan.name.rsplit('-', 1)[-1])}})
    data.entry = ModelRegistryEntry(name='literal-model', contract={'model_id': 'literal'})
    planner.project.add_item(data.entry)
    return data


def test_unknown_instrument_uses_declared_structural_teacher_and_runtime_repair(runtime_fixture):
    data = runtime_fixture
    original = deepcopy(data.intent.to_dict())
    result = inference.infer_schedule(data.planner, data.entry, data.intent,
        {'mode': 'teacher_assist', 'teacher_restarts': 2, 'objective_preference': {'objective:score': 1.}})
    assert result.name == 'ready-44' and result.status == 'FEASIBLE'
    assert data.events == [('plan', 42), ('teacher', 43, 1, False), ('plan', 43), ('teacher', 44, 2, False), ('plan', 44), ('repair', 'ready-44')]
    assert result.diagnostics['learned_teacher']['generator_id'] == 'REFERENCE_SOLVER'
    assert result.diagnostics['learned_teacher']['engine']['plugin_id'] == 'laboratory-baseline'
    assert result.diagnostics['learned']['final_validation_required'] is True
    assert data.intent.to_dict() == original


def test_unknown_instrument_ood_uses_baseline_without_proposal_or_teacher(runtime_fixture):
    data = runtime_fixture
    data.bundle.ood = lambda *args, **kwargs: {'detected': True, 'reasons': ['literal']}
    result = inference.infer_schedule(data.planner, data.entry, data.intent, {'mode': 'teacher_assist'})
    assert data.events == [('plan', 42)]
    assert result.diagnostics['learned']['fallback']['reason'] == 'OUT_OF_DISTRIBUTION'


def test_l1_screening_uses_adapter_teacher_and_preserves_true_evaluator(runtime_fixture, monkeypatch, tmp_path):
    from mission_planner.plugins.outer.optimization import learned
    data = runtime_fixture
    data.intent.scenario.config['learned_outer'] = {'model_entry': data.entry.name,
        'offspring_multiplier': 2, 'exploration_fraction': 0., 'ood_range_tolerance': 0.}
    evaluator = object()
    def optimize(intent, variables, actual_evaluator, directory, **kwargs):
        assert actual_evaluator is evaluator
        assert kwargs['selector_contract']['predictions_are_physical_labels'] is False
        candidates = [intent.clone(), intent.clone()]
        candidates[1].seed += 1
        selected, details = kwargs['candidate_selector'](candidates, 1, 0)
        assert selected == [1]
        assert all(row['teacher']['generator_id'] == 'REFERENCE_SOLVER' for row in details['screening'])
        return {'front': []}
    monkeypatch.setattr(learned, 'OuterOptimizer', lambda **kwargs: NS(optimize=optimize))
    result = learned.LearnedOuterOptimizer(data.planner).optimize(data.intent, [], evaluator, tmp_path, bundle=data.bundle)
    assert result == {'front': [], 'learned_fallback': None}
    assert data.events == [('teacher', 42, 0, False), ('plan', 42), ('teacher', 43, 0, False), ('plan', 43)]


def test_msb_propose_and_learned_check_repair_need_no_builtin_instrument_or_operation(runtime_fixture, monkeypatch):
    from mission_planner.plugins.outer.optimization.learned import LearnedOuterOptimizer
    from mission_planner.plugins.scheduler.optimization.learned import LearnedScheduler
    data = runtime_fixture
    engine = LearnedScheduler(data.planner)
    data.planner.registry.register(engine)
    assert engine.spec.scenarios == LearnedOuterOptimizer(data.planner).spec.scenarios == ['laboratory']
    monkeypatch.setattr(inference, 'decode_proposals', lambda *args: ([{'actions': []}], {}))
    result = data.planner.propose(data.intent, model_entry=data.entry.name, configuration={'mode': 'neural_proposal_gds_repair'})
    assert result.status == 'FEASIBLE' and data.events == [('repair', 'neural-proposal')]
    twin = object()
    assert engine.check(result, twin=twin, dynamics=False) is result
    assert data.bindings[-1] is twin
    assert engine.repair(result, DynamicConstraintFeedback(name='literal')).status == 'FEASIBLE'
    assert data.planner.journal.entries[-1]['operation'] == 'propose'


@pytest.mark.parametrize('damage', ['missing_factory', 'wrong_kind', 'wrong_scenario', 'missing_repair', 'learned_recursion'])
def test_invalid_baseline_is_rejected_before_plan(runtime_fixture, damage):
    from mission_planner.plugins.scheduler.optimization.learned import LearnedScheduler
    data = runtime_fixture
    if damage == 'missing_factory':
        data.adapter.runtime_scheduler = None
    else:
        engine = data.solver()
        if damage == 'wrong_kind': engine.spec.kind = 'twin'
        elif damage == 'wrong_scenario': engine.spec.scenarios = ['another']
        elif damage == 'missing_repair': engine.repair = None
        else: engine = LearnedScheduler(data.planner)
        data.adapter.runtime_scheduler = lambda *args, **kwargs: engine
    with pytest.raises(PlannerError, match='TRAINING_RUNTIME_'):
        runtime.runtime_scheduler(data.planner, data.intent.scenario)
    assert data.events == []


@pytest.mark.parametrize('value', [None, -1, True, 1.5])
def test_native_counter_is_explicit_and_integral(runtime_fixture, value):
    data = runtime_fixture
    data.adapter.native_calls = lambda counter: value
    with pytest.raises(PlannerError, match='TRAINING_RUNTIME_INVALID'):
        runtime.native_calls(data.planner, data.intent.scenario, NS(calls=2))
    data.adapter.native_calls = None
    with pytest.raises(PlannerError, match='TRAINING_RUNTIME_UNSUPPORTED'):
        runtime.native_calls(data.planner, data.intent.scenario, NS(calls=2))


def test_l1_benchmark_child_preserves_plugins_and_binds_counted_twin(runtime_fixture, tmp_path):
    from mission_planner.plugins.training.graph_transformer.evaluation.outer_benchmark import run_method
    from training.graph_transformer.evaluation.benchmark_fixtures import configuration
    data = runtime_fixture
    data.planner.registry.engines['twin', 'fixture-twin'].simulate_nominal = lambda *args: None
    original = deepcopy(data.intent.to_dict())
    def optimize(candidate, variables, evaluator, directory, **kwargs):
        child = evaluator.__self__
        assert child.registry.application_plugins() == data.planner.registry.application_plugins()
        assert candidate.scenario.profile.scheduler == 'laboratory-baseline'
        engine = child.registry.resolve('scheduler', candidate.scenario)
        assert engine.twin is data.bindings[-1]
        assert child.registry.resolve('twin', candidate.scenario) is engine.twin
        engine.twin.simulate_nominal(None, 42)
        return {'front': [], 'evaluation_count': 0, 'screened_candidates': 0}
    from mission_planner.plugins.outer.optimization.nsga import OuterOptimizer
    optimizer = OuterOptimizer()
    optimizer.spec.scenarios = ['laboratory']
    optimizer.optimize = optimize
    data.planner.registry.engines['outer', 'nsga'] = optimizer
    result = run_method(data.planner, data.entry, data.bundle, data.intent, [], configuration(), tmp_path / 'method', 'classical')
    assert result['full_native_calls'] == result['twin_calls'] == 1
    assert result['baseline_engine']['plugin_id'] == 'laboratory-baseline'
    assert data.intent.to_dict() == original
    assert all(name != 'soap' for kind, name in data.planner.registry.engines)


def test_l2_benchmark_and_previous_use_same_custom_baseline_and_counting_twin(runtime_fixture, monkeypatch):
    """Три готовых входа, literal evaluation и model bundle; настоящие методы не считаются."""
    from mission_planner.domain import DatasetManifest
    from mission_planner.plugins.training.core.storage import publish_json, publish_records
    from mission_planner.plugins.training.graph_transformer.data.instance_contract import build_instance
    from mission_planner.plugins.training.graph_transformer.evaluation import benchmark, model_diagnostics
    from mission_planner.plugins.training.graph_transformer.evaluation.production_comparison import (
        run_previous,
    )
    from training.graph_transformer.evaluation.benchmark_fixtures import configuration, ranking
    data = runtime_fixture
    rows = []
    for name, split in [('a', 'test'), ('b', 'test'), ('ood', 'ood_test')]:
        intent = data.intent.clone()
        intent.name = name
        record = build_instance(data.planner, intent, instance_id=name, family_id=name, split=split)
        ref = publish_json(data.planner, 'literal-input', record)
        rows.append({'instance_id': name, 'family_id': name, 'split': split, 'reference': ref.to_dict()})
    index, _ = publish_records(data.planner, 'instances-index', rows)
    dataset = DatasetManifest(name='ready-dataset', manifest={'dataset_id': 'literal-dataset'}, artifacts=[index])
    data.entry.contract.update(weights_sha256='literal', training_dataset_id='literal-dataset', trained_stages=['simulator_value_training'])
    data.planner.project.set_item(data.entry.name, data.entry)
    data.planner.project.add_item(dataset)
    data.planner.registry.engines['twin', 'fixture-twin'].simulate_nominal = lambda *args: None
    config = configuration()
    config.update(role='l2', objective_absolute_tolerance={'score': 0.}, ranking_preference={'objective:score': 1.},
        inference={'mode': 'teacher_assist', 'teacher_restarts': 2, 'objective_preference': {'objective:score': 1.}})
    monkeypatch.setattr(benchmark, 'software_manifest', lambda **kwargs: {'literal': True})
    monkeypatch.setattr(benchmark, 'ranking_benchmark', lambda *args: ranking())
    monkeypatch.setattr(model_diagnostics, 'evaluate_model_diagnostics', lambda *args, **kwargs: {'measured_test_family_coverage': True})
    evaluations = []
    def evaluate(planner, plan, seed, counted, **kwargs):
        assert counted is data.bindings[-1]
        counted.simulate_nominal(plan, seed)
        evaluations.append(plan.name)
        return {'structural_feasible': True, 'simulation_success': True, 'objectives': {'score': 1.}}
    monkeypatch.setattr(benchmark, 'evaluate_plan', evaluate)
    result = data.planner.benchmark(data.entry, dataset=dataset.name, configuration=config)
    assert len(result.records) == 3 and len(evaluations) == 6
    assert all(row[method]['baseline_engine']['plugin_id'] == 'laboratory-baseline'
        and row[method]['full_native_calls'] == row[method]['twin_calls'] == 1
        for row in result.records for method in ('gds', 'learned'))
    # Previous comparison uses its own previously approved search configuration.
    config['previous_production'] = {'approved_configuration': {'inference': config['inference']}}
    record = deepcopy(result.records[0])
    report = run_previous(data.planner, data.entry, dataset, [record], config, data.planner.run_directory / 'previous')
    assert report['status'] == 'evaluated'
    assert record['previous']['baseline_engine']['plugin_id'] == 'laboratory-baseline'
    assert record['previous']['full_native_calls'] == record['previous']['twin_calls'] == 1
    assert all(name != 'soap' for kind, name in data.planner.registry.engines)
