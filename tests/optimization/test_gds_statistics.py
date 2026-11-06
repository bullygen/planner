"""Native счётчики на 1–2 искусственных действиях и вложенных scopes; без SOAP."""

from types import SimpleNamespace as NS

import gds
import pytest

from mission_planner.errors import PlannerError
from mission_planner.plugins.scheduler.optimization.statistics import ProblemAudit
from mission_planner.plugins.scheduler.optimization.statistics import count_gds
from mission_planner.plugins.scheduler.optimization.statistics import measure_gds
from mission_planner.plugins.scheduler.optimization.statistics import measured_search
from mission_planner.plugins.scheduler.optimization.statistics import sum_gds


def options():
    value = gds.SolverOptions()
    value.iterations, value.restarts, value.repair_steps = 2, 3, 5
    return value


def test_native_exhaustion_counts_all_restarts_and_repairs():
    # Два обязательных действия на одном слоте/ресурсе: решения нет.
    problem = gds.make_parallel_jobs(1, 1, [1, 1], capacity=1).compile()
    result = gds.solve_gds(problem, options())
    assert not result.feasible
    assert result.search_statistics == {"solve_gds_calls": 1, "network_starts": 3,
        "network_restarts": 2, "network_steps": 6, "min_conflicts_calls": 3, "repair_steps": 15}


def test_native_early_success_does_not_claim_configured_restart_limit():
    problem = gds.make_parallel_jobs(1, 1, [1], capacity=1).compile()
    config = options()
    config.restarts = 8
    result = gds.solve_gds(problem, config)
    assert result.feasible
    assert result.search_statistics["network_starts"] == 1
    assert result.search_statistics["network_restarts"] == 0
    assert 1 <= result.search_statistics["network_steps"] <= 2
    assert gds.min_conflicts(problem, [0], config).search_statistics == {"min_conflicts_calls": 1, "repair_steps": 0}


def test_problem_audit_sums_initial_repair_and_fallback_solver_once():
    with measure_gds() as counters:
        audit = ProblemAudit()
        problem = audit.compile(gds.make_parallel_jobs(1, 1, [1, 1], capacity=1))
        audit.solve("min_conflicts", gds.min_conflicts, problem, [0, 0], options())
        audit.solve("solve_gds", gds.solve_gds, problem, options())
    result = counters.result()
    assert result["compiled_problems"] == 1 and result["native_solver_invocations"] == 2
    assert result["min_conflicts_calls"] == 4 and result["repair_steps"] == 20
    assert result["actual_restarts"] == 2 and result["network_starts"] == 3
    assert result["configured_restart_limits"] == {"3": 1} and result["complete"]


def test_nested_rejected_candidates_and_repair_do_not_double_count():
    @measured_search
    def plan():
        count_gds(compiled_problems=1, transition_provider_calls=4, network_restarts=2)
        return NS(diagnostics={})
    @measured_search
    def repair():
        plan()  # Отвергнутый вариант тоже расходовал поиск.
        return plan()
    with measure_gds("outer") as counters:
        returned = repair()
        other = plan()
    assert returned.diagnostics["gds_counters"]["transition_provider_calls"] == 8
    assert counters.result()["transition_provider_calls"] == 12
    assert counters.result()["actual_restarts"] == 6
    merged = sum_gds([{"gds": returned.diagnostics["gds_counters"]}, {"gds": other.diagnostics["gds_counters"]}])
    assert merged["compiled_problems"] == 3 and merged["transition_provider_calls"] == 12
    with measure_gds() as independent:
        pass
    assert independent.result()["compiled_problems"] == 0


def test_native_exception_records_actual_provider_calls_but_not_fabricated_restarts():
    with measure_gds() as counters:
        audit = ProblemAudit()
        problem = audit.compile(gds.make_parallel_jobs(1, 1, [1], capacity=1))
        def fails(*args):
            count_gds(transition_provider_calls=1)
            raise RuntimeError("fixture")
        with pytest.raises(RuntimeError, match="fixture"):
            audit.solve("solve_gds", fails, problem, options())
    result = counters.result()
    assert result["transition_provider_calls"] == 1 and result["native_solver_failures"] == 1
    assert result["actual_restarts"] is None and not result["complete"]
    assert not sum_gds([{"gds": result}])["complete"]


def test_incomplete_result_and_missing_method_are_not_silently_accepted():
    with measure_gds() as counters:
        audit = ProblemAudit()
        problem = audit.compile(gds.make_parallel_jobs(1, 1, [1], capacity=1))
        with pytest.raises(PlannerError, match="GDS_COUNTER_API_REQUIRED"):
            audit.solve("solve_gds", lambda *args: NS(), problem, options())
    assert not counters.result()["complete"]
    assert sum_gds([{}])["actual_restarts"] is None


def test_compile_rejection_has_zero_native_restarts_and_unknown_internal_cache():
    def rejects(*, diagnostics):
        count_gds(operation_provider_calls=1)
        raise ValueError("empty domain")
    with measure_gds() as counters:
        with pytest.raises(ValueError, match="empty domain"):
            ProblemAudit().compile(NS(compile=rejects))
    result = counters.result()
    assert result["actual_restarts"] == 0 and result["native_counts_complete"]
    assert result["model_calls"] is None and not result["complete"]
    assert result["operation_provider_calls"] == 1


@pytest.mark.parametrize("fail_at", [1, 4])
def test_public_diagnostics_preserve_measured_work_on_native_failure(fail_at):
    problem = gds.make_parallel_jobs(1, 1, [1, 1], capacity=1)
    calls = []
    error = LookupError("provider failure")
    def provider(compiled, state):
        calls.append(state)
        if len(calls) == fail_at:
            raise error
        return gds.NetworkWeights()
    problem.set_network_weight_provider(provider, "fixture")
    with measure_gds() as counters:
        audit = ProblemAudit()
        compiled = audit.compile(problem)
        with pytest.raises(LookupError) as caught:
            audit.solve("solve_gds", gds.solve_gds, compiled, options())
    assert caught.value is error and len(calls) == fail_at
    result = counters.result()
    diagnostics = result["last_native_failure"]
    assert diagnostics["status"] == "partial"
    assert diagnostics["failed_operation"] == "network_weight_provider"
    assert result["native_counts_complete"] and not result["complete"]
    assert result["actual_restarts"] == diagnostics["search_statistics"]["network_restarts"]
    assert result["network_steps"] == diagnostics["search_statistics"]["network_steps"]
    assert result["network_weight_updates"] == fail_at - 1


def test_compile_callback_failure_keeps_public_diagnostics_and_exception():
    problem = gds.make_parallel_jobs(1, 2, [1])
    error = LookupError("duration")
    def broken(request):
        raise error
    problem.set_duration_provider(broken, "fixture")
    with measure_gds() as counters:
        with pytest.raises(LookupError) as caught:
            ProblemAudit().compile(problem)
    assert caught.value is error
    result = counters.result()
    assert result["actual_restarts"] == 0
    assert result["last_native_failure"]["search_statistics"]["model_calls"] == 1
    assert result["model_calls"] == 1 and result["model_cache_hits"] is None
    assert sum_gds([{"gds": result}])["model_calls"] == 1
    assert result["last_native_failure"]["failed_operation"] == "duration_provider"
