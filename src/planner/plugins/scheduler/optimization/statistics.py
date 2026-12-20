"""L2, все варианты: фактические GDS счётчики без повторного запуска поиска.

Вложенные plan/repair/calibration учитывают каждое native событие один раз
в каждом охватывающем scope. ContextVar изолирует независимые вызовы.
Сохраняются только суммы, а не список всех поисков/переходов в памяти.
"""

from collections import Counter
from contextlib import contextmanager
from contextvars import ContextVar
from copy import copy
from functools import wraps

import gds

from planner.errors import PlannerError

# Общие зависимости поиска. Имена сохраняются в implementation_manifest.
GDS_FILES = {
    "plan_validation": "../../../domain/plans/__init__.py",
    "checker": "../checker.py",
    "search_runtime": "statistics.py",
    "goal_references": "../../../domain/rules/goal_references.py",
    "precedence_contract": "../../../domain/precedence.py",
    "preference_contract": "../../../domain/preferences.py",
    "concurrent_resources": "../constraints/concurrent_resources.py",
}
SOLVER_METHODS = ("solve_gds", "greedy", "min_conflicts")
NATIVE_FIELDS = ("solve_gds_calls", "network_starts", "network_restarts", "network_steps", "min_conflicts_calls", "repair_steps")
FIELDS = (*NATIVE_FIELDS, "compiled_problems", "compilation_failures", "native_solver_invocations", "native_solver_failures",
          "operation_provider_calls", "transition_provider_calls", "schedule_validator_calls", "model_calls", "model_cache_hits",
          "network_weight_updates", "network_weight_provider_calls")
_ACTIVE = ContextVar("gds_search_counters", default=())


class SearchCounters:
    def __init__(self, scope):
        self.scope, self.counts, self.restart_limits, self.unavailable = scope, Counter(), Counter(), set()
        self.last_native_failure = None

    def merge(self, result):
        if result is None:
            self.unavailable.update(("native_search_statistics", "compiled_cache_statistics", "missing_method_scope"))
            return
        self.counts.update({key: result[key] for key in FIELDS if type(result.get(key)) is int})
        self.restart_limits.update(result.get("configured_restart_limits", {}))
        self.unavailable.update(result.get("unavailable", []))
        if result.get("last_native_failure"):
            self.last_native_failure = result["last_native_failure"]
        if not result.get("complete"):
            self.unavailable.add("incomplete_method_scope")

    def result(self):
        values = {key: self.counts[key] for key in FIELDS}
        if "greedy_search_statistics" in self.unavailable:
            for field in NATIVE_FIELDS:
                values[field] = None
        for key in ("model_calls", "model_cache_hits"):
            if "compiled_cache_statistics" in self.unavailable or key in self.unavailable:
                values[key] = None
        return {"schema": "gds-search-counters-1.0", "scope": self.scope, **values,
                "actual_restarts": None if "native_search_statistics" in self.unavailable else self.counts["network_restarts"],
                "configured_restart_limits": dict(self.restart_limits), "complete": not self.unavailable,
                "native_counts_complete": not {"native_search_statistics", "missing_method_scope"} & self.unavailable,
                "unavailable": sorted(self.unavailable),
                "last_native_failure": self.last_native_failure,
                "restart_definition": "network_restarts_excludes_first_start_of_each_solve_gds_call"}


def sum_gds(outcomes):
    counters = SearchCounters("sum_of_measured_benchmark_method_scopes")
    for outcome in outcomes:
        counters.merge(outcome.get("gds"))
    return counters.result()


def count_gds(**values):
    """Число действительных provider/native событий, не предсказание стоимости."""
    for counters in _ACTIVE.get():
        counters.counts.update(values)


def unavailable(field):
    for counters in _ACTIVE.get():
        counters.unavailable.add(field)


@contextmanager
def measure_gds(scope="all_GDS_invocations_in_this_scope"):
    counters = SearchCounters(scope)
    token = _ACTIVE.set((*_ACTIVE.get(), counters))
    try:
        yield counters
    finally:
        _ACTIVE.reset(token)


def measured_search(method):
    """Верхний план хранит сумму также отвергнутых ветвей calibration/momentum."""
    @wraps(method)
    def call(*args, **kwargs):
        with measure_gds("all_GDS_invocations_inside_" + method.__name__) as counters:
            result = method(*args, **kwargs)
        result.diagnostics["gds_counters"] = counters.result()
        return result
    return call


def with_solver_method(self, method):
    if method not in self.spec.capabilities['solver_methods']:
        raise PlannerError('GDS_METHOD_UNAVAILABLE', 'Метод не поддерживает выдачу одного расписания', method=method)
    bound = copy(self)
    bound.solver_method = method
    return bound


def with_twin(self, twin):
    """Связать модель с отдельным запросом, сохранив реестр и другие проекты."""
    bound = copy(self)
    bound.twin = twin
    return bound


def solver_options(seed, settings):
    options = gds.SolverOptions()
    options.detailed_traces = False
    options.seed = seed
    for key, value in settings.items():
        if not hasattr(options, key):
            raise PlannerError("ENGINE_OPTION_UNKNOWN", "Неизвестный параметр GDS", option=key)
        setattr(options, key, value)
    return options


class ProblemAudit:
    """Cache дельты одной compiled problem + native статистика каждого solver call."""

    def __init__(self):
        self.compiled, self.cache = None, (0, 0)
        self.calls = []

    def cache_delta(self):
        current = self.compiled.cache_statistics()
        count_gds(model_calls=current[0] - self.cache[0], model_cache_hits=current[1] - self.cache[1])
        self.cache = current

    def compile(self, problem):
        count_gds(compiled_problems=1)
        diagnostics = gds.RunDiagnostics()
        try:
            self.compiled = problem.compile(diagnostics=diagnostics)
        except Exception:
            count_gds(compilation_failures=1)
            self.record_failure(diagnostics)
            statistics = diagnostics.search_statistics
            for key in ("model_calls", "model_cache_hits"):
                if key in statistics:
                    count_gds(**{key: statistics[key]})
                else:
                    unavailable(key)
            unavailable("compile_invocation_incomplete")
            raise
        self.cache_delta()
        return self.compiled

    def initial_assignment(self, scheduler, intent, goals, quantum, origin=0.):
        """Переносим старты из принятого плана только при явном ремонте."""
        if not getattr(scheduler, '_repairing', False) or not intent.initial_schedule:
            return []
        from planner.plugins.scheduler.optimization.search_view import assignment_for_schedule
        return assignment_for_schedule(self.compiled, goals, intent.initial_schedule, quantum, origin)

    def search(self, method, options, initial=None):
        """Считать одну попытку вызова любого из трёх методов GDS."""
        self.calls.append(method)
        count_gds(native_solver_invocations=1)
        previous_diagnostics = options.diagnostics
        diagnostics = options.diagnostics = gds.RunDiagnostics()
        required = set(NATIVE_FIELDS) if method == "solve_gds" else {"min_conflicts_calls", "repair_steps"}
        if method == "solve_gds":
            for counters in _ACTIVE.get():
                counters.restart_limits[str(options.restarts)] += 1
        try:
            if method == 'greedy':
                result = gds.greedy(self.compiled, options)
            elif method == 'min_conflicts':
                result = gds.min_conflicts(self.compiled, initial, options)
            elif initial:
                result = gds.solve_gds(self.compiled, options, initial)
            else:
                result = gds.solve_gds(self.compiled, options)
            statistics = getattr(result, "search_statistics", None)
            if method == 'greedy' and not statistics:
                unavailable('native_search_statistics')
                unavailable('greedy_search_statistics')
                return result
            if (not isinstance(statistics, dict) or not required <= set(statistics)
                    or any(type(value) is not int or value < 0 for value in statistics.values())):
                raise PlannerError("GDS_COUNTER_API_REQUIRED", "Нужен GDS wheel закреплённой версии с native search_statistics")
            count_gds(**{key: statistics.get(key, 0) for key in NATIVE_FIELDS})
            count_gds(network_weight_updates=statistics.get('network_weight_updates', 0))
            return result
        except Exception:
            count_gds(native_solver_failures=1)
            self.record_failure(diagnostics)
            statistics = diagnostics.search_statistics
            count_gds(**{key: value for key, value in statistics.items()
                         if key in (*NATIVE_FIELDS, "network_weight_updates")})
            if diagnostics.status != "partial" or not required <= set(statistics):
                unavailable("native_search_statistics")
            unavailable("native_invocation_incomplete")
            raise
        finally:
            options.diagnostics = previous_diagnostics
            self.cache_delta()

    @staticmethod
    def record_failure(diagnostics):
        """Снимок публичной диагностики; исходное исключение сохраняет свой тип."""
        if diagnostics.status != "partial":
            return
        snapshot = {key: getattr(diagnostics, key) for key in
                    ("status", "phase", "operation", "failed_operation", "attempts", "completed", "search_statistics")}
        for counters in _ACTIVE.get():
            counters.last_native_failure = snapshot
