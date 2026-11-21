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
