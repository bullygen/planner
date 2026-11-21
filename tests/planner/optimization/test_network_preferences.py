"""L2: подключение generic динамических весов; два слота, без L3 и науки."""

from types import SimpleNamespace

import gds
import pytest

from planner.errors import PlannerError
from planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
from planner.plugins.scheduler.optimization.network_preferences import install_network_weights
from planner.plugins.scheduler.optimization.statistics import ProblemAudit
from planner.plugins.scheduler.optimization.statistics import measure_gds
from tests.planner.optimization.test_gds_network_weights import problem
from tests.planner.optimization.test_gds_network_weights import weights
from tests.planner.optimization.test_soft_preferences import intent


def test_plugin_provider_reaches_native_solver_and_counters():
    with measure_gds() as counts:
        value = problem()
        capture = {}
        install_network_weights(value, lambda domains, state: weights([-2., 2.]), version='literal-v1', capture=capture)
        audit = ProblemAudit()
        compiled = audit.compile(value)
        options = gds.SolverOptions()
        options.iterations, options.restarts, options.repair_steps = 1, 1, 1
        result = audit.solve('solve_gds', gds.solve_gds, compiled, options)
    assert result.feasible and result.placements[0].start == 1
    assert counts.result()['network_weight_provider_calls'] == counts.result()['network_weight_updates'] == 2
    assert counts.result()['complete']
    assert capture['calls'] == 2 and len(capture['frames']) == 2
    assert all(f['biases']==[-2.,2.] and len(f['state'][0])==2 for f in capture['frames'])


def test_provider_exception_records_attempt_and_measured_partial_native_cost():
    with measure_gds() as counts:
        value = problem()
        def fail(domains, state):
            raise RuntimeError('literal provider failed')
        install_network_weights(value, fail, version='literal-v1')
        audit = ProblemAudit()
        with pytest.raises(RuntimeError, match='literal provider failed'):
            audit.solve('solve_gds', gds.solve_gds, audit.compile(value), gds.SolverOptions())
    report = counts.result()
    assert report['network_weight_provider_calls'] == 1
    assert report['native_solver_failures'] == 1 and report['native_counts_complete']
    assert report['actual_restarts'] == 0 and report['network_starts'] == 1
    assert report['last_native_failure']['status'] == 'partial' and not report['complete']


def test_scheduler_extension_gets_exact_local_time_contract(monkeypatch):
    captured = {}
    def factory(self, **context):
        captured.update(context)
        return lambda compiled, state: weights([p.start for row in compiled.domains for p in row])
    monkeypatch.setattr(GdsScheduler, 'network_weight_provider', factory)
    value = intent()
    value.scenario.horizon_s = 2.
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


def test_missing_native_capability_is_rejected_before_scheduling(monkeypatch):
    monkeypatch.setattr(gds, 'capabilities', lambda: {})
    with pytest.raises(PlannerError, match='ENGINE_CAPABILITY_REQUIRED'):
        GdsScheduler()
    install_network_weights(SimpleNamespace(), None, version='v1')
