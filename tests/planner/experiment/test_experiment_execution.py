"""Existing queue, fixed budgets, real small antenna pipeline and bound evidence."""

import json
from copy import deepcopy

import pytest
from tests.planner.experiment.test_experiment_protocol import definition

from planner.runtime.compute_budget import RuntimeBudget, resolve_limits
from planner.errors import PlannerError
from tests.planner.fixtures.antenna import demo_intent


def protocol_definition():
    value = definition()
    value.update(protocol_id='antenna-queue-contract', experiment_family='intent_evaluation', scenario_id='antennaarray',
        hypothesis='An already feasible small case is unaffected by an unused repair allowance',
        scientific_goal='Pipeline contract with declared synthetic antenna inputs, not mission validation')
    # Два последовательных наблюдения достаточны для проверки сохранённого
    # плана, физического исполнения и привязки receipt. Масштаб поиска
    # проверяется отдельно; бюджет этого контрактного теста остаётся 30 s.
    intent = demo_intent(scan_count=2)
    value['inputs']['cases'] = [{'case_id': 'small', 'family_id': 'synthetic-family', 'split': 'test',
                                'snapshot': {'intent': intent.to_dict()}}]
    value['uncertainty'].update(seeds=[17], families=['synthetic-family'])
    value['partitions']['test'] = ['synthetic-family']
    value['methods'] = [{'method_id': name, 'configuration': {'scheduler': 'gds', 'repair_limit': repairs,
                         'gds': {'iterations': 4, 'restarts': 1, 'repair_steps': 8}}}
                        for name, repairs in [('reference', 0), ('candidate', 1)]]
    value['metrics'] = [
        {'metric_id': 'objective:scheduled_time', 'label': 'Scheduled scan time', 'definition': 'Total scheduled science-scan duration after L2/L3 validation',
         'unit': 's', 'direction': 'max', 'scope': 'model_feasible', 'kind': 'engineering', 'required': True, 'requires_identifiable': False},
        {'metric_id': 'compute:wall_time_s', 'label': 'Worker wall time', 'definition': 'Complete worker process lifetime',
         'unit': 's', 'direction': 'min', 'scope': 'structural', 'kind': 'compute', 'required': True, 'requires_identifiable': False}]
    value['aggregation']['plots'] = ['objective:scheduled_time']
    value['fidelity_policy']['required_checks'] = ['structural', 'dynamics', 'compute_budget']
    value['compute_budget'].update(wall_time_s=30., cpu_time_s=30., rss_bytes=512 * 1024**2, disk_bytes=16 * 1024**2)
    value['artifact_policy']['formats'] = ['json', 'csv']
    return value


def test_zero_native_budget_is_an_enforced_limit(tmp_path):
    budget = RuntimeBudget(tmp_path, resolve_limits({'simulator_calls': 0}))
    assert json.loads((tmp_path / 'simulator-calls.json').read_text())['count'] == 0
    with pytest.raises(PlannerError, match='COMPUTE_BUDGET_EXHAUSTED'):
        budget.consume_simulator_call()
    assert budget.calls == 0


def test_scoped_reproduction_budget_preserves_outer_counters_and_restores_context(tmp_path):
    from planner.ports.runtime_budget import (
        budget_scope,
        consume_simulator_call,
        install_budget,
        memory_budget_bytes,
    )
    (tmp_path / 'outer').mkdir(); (tmp_path / 'inner').mkdir(); (tmp_path / 'different').mkdir()
    limits = resolve_limits({'simulator_calls': 1, 'rss_bytes': 1024**2})
    outer = RuntimeBudget(tmp_path / 'outer', limits)
    inner = RuntimeBudget(tmp_path / 'inner', limits)
    other = RuntimeBudget(tmp_path / 'different', limits | {'rss_bytes': 2 * 1024**2})
    install_budget(outer)
    try:
        with budget_scope(inner) as active:
            assert active is outer
            consume_simulator_call()
        assert outer.calls == 1 and inner.calls == 0
        with pytest.raises(PlannerError, match='COMPUTE_BUDGET_CONTEXT'), budget_scope(other):
            pytest.fail('Different nested budget must not replace the active limit')
        assert memory_budget_bytes() == 1024**2
    finally:
        install_budget(None)
    with budget_scope(inner):
        assert memory_budget_bytes() == 1024**2
    assert memory_budget_bytes() is None


def test_method_cannot_override_declared_pairing_seed():
    from planner.plugins.experiment.experiments import ExperimentProtocol
    from planner.plugins.experiment.intent_experiment import IntentEvaluationFamily
    value = deepcopy(protocol_definition()); value['methods'][0]['configuration']['gds']['seed'] = 99
    with pytest.raises(PlannerError, match='EXPERIMENT_METHOD_INVALID'):
        IntentEvaluationFamily().validate(ExperimentProtocol.from_dict(value))
