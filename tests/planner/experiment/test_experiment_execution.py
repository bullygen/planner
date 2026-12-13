"""Existing queue, fixed budgets, real small antenna pipeline and bound evidence."""

import json

import pytest
from tests.fixtures.experiment import definition, protocol_definition

from planner.runtime.compute_budget import RuntimeBudget, resolve_limits
from planner.errors import PlannerError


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
    value = protocol_definition(); value['methods'][0]['configuration']['gds']['seed'] = 99
    with pytest.raises(PlannerError, match='EXPERIMENT_METHOD_INVALID'):
        IntentEvaluationFamily().validate(ExperimentProtocol.from_dict(value))


def test_worker_checks_one_cell_and_respects_custom_limits(tmp_path):
    from types import SimpleNamespace
    from unittest.mock import patch
    from planner.plugins.experiment.experiments import ExperimentProtocol, protocol_product
    from planner.plugins.experiment.runs import execution

    product = protocol_product(ExperimentProtocol.from_dict(definition()))
    cell = dict(case_id='a1', method_id='candidate', seed=1)
    task = execution.RunExperimentCase
    planner = SimpleNamespace(run_directory=tmp_path, materialize=lambda p: p,
                              registry=SimpleNamespace(application_plugins=lambda: ()))
    request = dict(operation='run_task', object_name=product.name, execution_kind='worker',
                   attributes=dict(cell, compute_budget=task.submission_budget(product, cell)),
                   execution_requirements=task.execution_requirements(product, cell))
    (tmp_path / 'request.json').write_text(json.dumps(request))
    # No family is installed. Budget checks must finish before the lookup.
    with patch.object(execution, 'select_cell', wraps=execution.select_cell) as select:
        with pytest.raises(PlannerError, match='EXPERIMENT_FAMILY_UNAVAILABLE'):
            task(planner).run_dataproduct(product, cell)
        assert select.call_count == 1

    class LargerBudget(task):
        @classmethod
        def submission_budget(cls, obj, attributes):
            return super().submission_budget(obj, attributes) | {'cpu_count': 2}

    with pytest.raises(PlannerError, match='TASK_BUDGET_CONFLICT'):
        LargerBudget(planner).run_dataproduct(product, cell)
    request['execution_requirements']['unexpected'] = 1
    (tmp_path / 'request.json').write_text(json.dumps(request))
    with pytest.raises(PlannerError, match='TASK_BUDGET_CONFLICT'):
        task(planner).run_dataproduct(product, cell)
