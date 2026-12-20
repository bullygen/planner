"""L2: подключение generic динамических весов; два слота, без L3 и науки."""

from types import SimpleNamespace

import gds
import pytest

from planner.errors import PlannerError
from planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
from planner.plugins.scheduler.optimization.network_preferences import install_network_weights
from planner.plugins.scheduler.optimization.statistics import ProblemAudit
from planner.plugins.scheduler.optimization.statistics import measure_gds
from tests.planner.fixtures.network import problem
from tests.planner.fixtures.network import weights
from tests.fixtures.gds_inputs import intent


@pytest.mark.parametrize(('biases', 'expected_start'), [([-2., 2.], 1), ([2., -2.], 0)])
def test_plugin_provider_reaches_native_solver_and_counters(biases, expected_start):
    with measure_gds() as counts:
        value = problem()
        install_network_weights(value, lambda domains, state: weights(biases), version='literal-v1')
        audit = ProblemAudit()
        audit.compile(value)
        options = gds.SolverOptions()
        options.iterations, options.restarts, options.repair_steps = 1, 1, 1
        result = audit.search('solve_gds', options)
    assert result.feasible and result.placements[0].start == expected_start
    assert counts.result()['network_weight_provider_calls'] == counts.result()['network_weight_updates'] == 2
    assert counts.result()['complete']


def test_provider_exception_records_attempt_and_measured_partial_native_cost():
    with measure_gds() as counts:
        value = problem()
        def fail(domains, state):
            raise RuntimeError('literal provider failed')
        install_network_weights(value, fail, version='literal-v1')
        audit = ProblemAudit()
        audit.compile(value)
        with pytest.raises(RuntimeError, match='literal provider failed'):
            audit.search('solve_gds', gds.SolverOptions())
    report = counts.result()
    assert report['network_weight_provider_calls'] == 1
    assert report['native_solver_failures'] == 1 and report['native_counts_complete']
    assert report['actual_restarts'] == 0 and report['network_starts'] == 1
    assert report['last_native_failure']['status'] == 'partial' and not report['complete']


@pytest.mark.parametrize("option", ["_callback_report", "_execution_order"])
def test_compile_rejects_internal_search_options(option):
    scheduler = GdsScheduler(physical_checks=False)
    with pytest.raises(TypeError, match=option):
        scheduler.compile(intent(), **{option: {}})


def test_scheduler_extension_gets_exact_local_time_contract(monkeypatch):
    captured = {}
    def factory(self, **context):
        captured.update(context)
        return lambda compiled, state: weights([p.start for row in compiled.domains for p in row])
    monkeypatch.setattr(GdsScheduler, 'network_weight_provider', factory)
    value = intent()
    value.snapshot.horizon_s = 2.
    value.goals.get_items()[0].duration_s = 1.
    scheduler = GdsScheduler(physical_checks=False)
    native, goals = scheduler.compile(value)
    compiled = native.compile()
    net = compiled.make_network()
    assert compiled.refresh_network_weights(net)
    assert net.get_unary_bias(0, 0) == 0 and net.get_unary_bias(0, 1) == 1
    assert captured['goals'] == tuple(goals)
    assert captured['origin_s'] == 0. and captured['quantum_s'] == 1.
    assert captured['window'] is None and captured['physical_callbacks'] is None
    assert scheduler.spec.capabilities['dynamic_network_weights']


@pytest.mark.parametrize('provider,version', [(3, 'v1'), (lambda *_: None, ''), (lambda *_: None, ' '),
                                             (lambda *_: None, 3)])
def test_invalid_configuration_rejected(provider, version):
    with pytest.raises(PlannerError, match='NETWORK_WEIGHT_PROVIDER_INVALID'):
        install_network_weights(problem(), provider, version=version)


def test_missing_schedule_validator_is_detected_before_problem_construction(monkeypatch):
    monkeypatch.setattr(gds, 'Problem', SimpleNamespace())
    with pytest.raises(PlannerError, match='ENGINE_CAPABILITY_REQUIRED'):
        GdsScheduler()


def test_missing_native_capability_is_rejected_before_scheduling(monkeypatch):
    monkeypatch.setattr(gds, 'capabilities', lambda: {})
    with pytest.raises(PlannerError, match='ENGINE_CAPABILITY_REQUIRED'):
        GdsScheduler()
    install_network_weights(SimpleNamespace(), None, version='v1')
