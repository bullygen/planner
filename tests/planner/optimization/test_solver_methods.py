"""L2 selects a single-schedule solve and retains suitability evidence from the native calls."""

import pytest

from planner import MissionPlanner
from planner.domain import MissionProject
from planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
from tests.planner.optimization.test_soft_preferences import intent, rule


@pytest.mark.parametrize('method', ['greedy', 'min_conflicts', 'solve_gds'])
def test_named_method_and_native_suitability(method):
    task = intent()
    task.scenario.config['constraints'] = [rule(source='0.25 + 0.05 * start', goal_ids=['scan-0'])]
    scheduler = GdsScheduler(physical_checks=False).with_solver_method(method)
    result = scheduler.plan(task)
    assert result.diagnostics['solver_calls'] == [method]
    assert result.diagnostics['engine']['capabilities']['solver_methods'] == ['solve_gds','greedy','min_conflicts']
    trace = result.diagnostics['gds_suitability']
    series, = [s for s in trace['series'] if s['source']=='placement_callback']
    assert len(series['points']) > 1 and not trace['partial']
    for t,x in series['points']:
        assert x == pytest.approx(0.25 + 0.05*t)
    if method=='greedy':
        counters = result.diagnostics['gds_counters']
        assert counters['actual_restarts'] is None and counters['network_steps'] is None


def test_population_algorithms_are_not_l2_operations():
    with MissionPlanner(MissionProject(name='methods')) as planner:
        contract = planner.operation_catalogue.resolve('schedule',{})
        for method in ('genetic','gde3'):
            with pytest.raises(ValueError):
                contract.validate_literals({'solver_method':method})


def test_global_repair_uses_the_supplied_placements_and_respects_local_or_explicit_search(monkeypatch):
    import gds
    from planner.domain import DynamicConstraintFeedback
    from tests.planner.optimization.test_soft_preferences import plan

    calls = []
    network, local = gds.solve_gds, gds.min_conflicts

    def solve(compiled, options, *assignment):
        calls.append(('solve_gds', [list(row) for row in assignment]))
        return network(compiled, options, *assignment)

    def minimize(compiled, assignment, options):
        calls.append(('min_conflicts', [list(assignment)]))
        return local(compiled, assignment, options)

    monkeypatch.setattr(gds, 'solve_gds', solve)
    monkeypatch.setattr(gds, 'min_conflicts', minimize)
    solver = GdsScheduler(physical_checks=False)
    task = intent(2)
    proposal = plan(task, [4., 4.])
    feedback = DynamicConstraintFeedback(name='feedback')
    for engine, candidate, scope, expected in (
        (solver, proposal, {}, ('solve_gds', [[4, 4]])),
        (solver, proposal, {'window_s': [0., 10.]}, ('min_conflicts', [[4, 4]])),
        (solver.with_solver_method('min_conflicts'), proposal, {}, ('min_conflicts', [[4, 4]])),
        (solver, plan(task, [4.]), {}, ('min_conflicts', [[4, -1]])),
    ):
        calls.clear()
        result = engine.repair(candidate, feedback, **scope)
        assert calls[0] == expected
        assert result.status == 'FEASIBLE' and len(result.actions) == 2
    calls.clear()
    assert solver.plan(task).status == 'FEASIBLE'
    assert calls == [('solve_gds', [])]
