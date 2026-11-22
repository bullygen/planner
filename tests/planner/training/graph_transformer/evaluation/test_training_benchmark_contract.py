"""Training §38: отрицательные исходы и итоговые метрики без научных запусков."""

from copy import deepcopy

import pytest

from planner.domain import DatasetManifest, ScheduleCandidate, Violation
from planner.plugins.training.core.storage import publish_json, publish_records, read_json
from planner.plugins.training.graph_transformer.data.instance_contract import build_instance
from planner.plugins.training.graph_transformer.evaluation import benchmark, model_diagnostics
from planner.plugins.training.graph_transformer.evaluation.production_comparison import (
    regression_metrics,
)
from planner.plugins.training.graph_transformer.inference import engine as inference

from tests.planner.training.graph_transformer.environment.test_training_runtime_contract import runtime_fixture
from tests.planner.training.graph_transformer.evaluation.benchmark_fixtures import admission_evidence, configuration, ranking


@pytest.mark.parametrize('search', [None, {}, {'fallback': None, 'ood': None},
    {'fallback': {}, 'ood': {}}, {'fallback': {'used': 0}, 'ood': {'detected': 1}}])
def test_missing_search_does_not_invent_neural_use_or_fallback(search):
    evidence = admission_evidence()
    rows, config, definitions = evidence['records'], evidence['configuration'], evidence['objective_definitions']
    for row in rows:
        row['learned'].update(search=search, structural_feasible=False, simulation_success=None, objectives=None)
        row['previous'] = deepcopy(row['gds'])
    result = benchmark.benchmark_metrics(rows, ranking(), definitions, config)
    assert result['test_instances'] == 2 and result['ood_instances'] == 1
    assert not result['passed'] and not result['gates']['uses_learned_planning']
    assert not result['gates']['ood_fallback'] and result['fallback_count'] == 0 and not result['all_fallback']
    assert not result['gates']['no_observed_hidden_physical_failure']
    assert result['algorithms']['learned']['structural_feasible_fraction'] == 0.
    assert result['algorithms']['learned']['physical_success_fraction'] == 0.
    assert all(not result['gates']['objective:' + name] for name in definitions)
    previous = regression_metrics(rows, ranking(), definitions, config, {'status': 'evaluated'})
    assert not previous['passed'] and not previous['gates']['no_observed_hidden_physical_failure']


def test_public_benchmark_keeps_pre_model_rejection_and_resumes_records(runtime_fixture, monkeypatch):
    data = runtime_fixture
    rows = []
    for name, split in [('a', 'test'), ('b', 'test'), ('ood', 'ood_test')]:
        intent = data.intent.clone()
        intent.name = name
        record = build_instance(data.planner, intent, instance_id=name, family_id=name, split=split)
        reference = publish_json(data.planner, 'literal-input', record)
        rows.append({'instance_id': name, 'family_id': name, 'split': split, 'reference': reference.to_dict()})
    index, _ = publish_records(data.planner, 'instances-index', rows)
    dataset = DatasetManifest(name='negative-fixture', manifest={'dataset_id': 'literal-dataset'}, artifacts=[index])
    data.entry.contract.update(weights_sha256='literal', training_dataset_id='literal-dataset', trained_stages=['simulator_value_training'])
    data.planner.project.set_item(data.entry.name, data.entry)
    data.planner.project.add_item(dataset)
    config = configuration()
    config.update(role='l2', objective_absolute_tolerance={'score': 0.}, ranking_preference={'objective:score': 1.},
                  inference={'mode': 'neural_proposal_gds_repair'})
    monkeypatch.setattr(benchmark, 'software_manifest', lambda **k: {'fixture': 'literal'})
    monkeypatch.setattr(benchmark, 'ranking_benchmark', lambda *a: {'family_accuracy': {}, 'pairs': 0})
    monkeypatch.setattr(model_diagnostics, 'evaluate_model_diagnostics', lambda *a, **k: {'measured_test_family_coverage': False})
    rejections = []
    def reject(intent):
        rejections.append(intent.name)
        return ScheduleCandidate(name='rejected-' + intent.name, scenario=intent.scenario.clone(), goals=intent.goals.clone(),
            status='INFEASIBLE', violations=[Violation(name='literal', code='BLOCK_DECISION_INVALID', message='Заданный отрицательный исход')])
    monkeypatch.setattr(data.solver, 'plan', lambda self, intent: reject(intent))
    from planner.domain import block_decisions
    monkeypatch.setattr(block_decisions, 'prepare_block_candidate', lambda intent: (intent, reject(intent)))
    def forbidden(*a, **k): pytest.fail('A rejected plan must not execute a model or L3/L4')
    monkeypatch.setattr(inference, 'decode_proposals', forbidden)
    monkeypatch.setattr(inference, 'value_prediction', forbidden)
    data.planner.registry.engines['twin', 'fixture-twin'].simulate_nominal = forbidden
    result = data.planner.benchmark(data.entry, dataset=dataset.name, configuration=config)
    assert len(rejections) == 6 and len(result.records) == 3
    assert not result.metrics['passed'] and result.metrics['fallback_count'] == 0
    assert not result.metrics['gates']['uses_learned_planning']
    for row in result.records:
        for method in ('gds', 'learned'):
            outcome = row[method]
            assert not outcome['structural_feasible'] and outcome['simulation_success'] is None
            assert outcome['objectives'] is None and outcome['search'] is None
            assert outcome['twin_calls'] == outcome['full_native_calls'] == 0
            assert outcome['violations'][0]['code'] == 'BLOCK_DECISION_INVALID'
            assert read_json(data.planner, outcome['plan_ref'])['status'] == 'INFEASIBLE'
    assert result.metrics['algorithms']['learned']['measured_execution']['plans'] == 2
    assert result.metrics['algorithms']['learned']['measured_execution']['fully_feasible_plan_rate'] == 0.
    assert result.metrics['ood_algorithms']['learned']['plans'] == 1
    monkeypatch.setattr(data.solver, 'plan', forbidden)
    monkeypatch.setattr(block_decisions, 'prepare_block_candidate', forbidden)
    repeated = data.planner.benchmark(data.entry, dataset=dataset.name, configuration=config)
    assert repeated.records == result.records and len(rejections) == 6
    assert not repeated.metrics['passed']

from tests.planner.training.graph_transformer.environment.test_training_runtime_contract import input_factory  # noqa: F401 - pytest fixture dependency
from tests.planner.training.graph_transformer.environment.test_training_runtime_contract import manifest_factory  # noqa: F401 - pytest fixture dependency


def test_l3_exception_preserves_l2_and_leaves_measurements_unknown(runtime_fixture):
    from planner.plugins.training.graph_transformer.evaluation.benchmark import evaluate_plan
    data=runtime_fixture
    plan=data.solver().plan(data.intent)
    class FailedTwin:
        def simulate_nominal(self,plan,seed):
            raise RuntimeError('test simulator failure')
    output=evaluate_plan(data.planner,plan,42,FailedTwin())
    assert output['structural_feasible'] is True and output['plan_ref']
    assert output['simulation_success'] is None and output['objectives'] is None
    assert output['error_stage']=='L3' and 'test simulator failure' in output['error']
