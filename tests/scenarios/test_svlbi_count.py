"""L1 scan-count decisions, real small GDS and literal L3 contracts."""

from copy import deepcopy
import json

import pytest

from mission_planner.domain import Action, ExperimentIntent, PlanEvaluation, ScheduleCandidate, TimeWindow
from mission_planner.domain.plans import require_checked
from mission_planner.errors import PlannerError
from mission_planner.plugins.outer.optimization.nsga import DecisionCodec
from mission_planner.plugins.outer.optimization.nsga import EvaluationCache
from mission_planner.plugins.outer.optimization.nsga import OuterOptimizer
from mission_planner.plugins.scheduler.checker import check_schedule
from mission_planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
from scenarios.test_svlbi_timing import intent
from scenarios.test_svlbi_timing import variables
from scenarios.test_svlbi_windows import TwinFixture


def count_spec(source, lower=1):
    anchor = next(g.name for g in source.goals.get_items() if g.kind == 'science_scan')
    return {'kind': 'svlbi_scan_count', 'goal_id': anchor, 'type': 'int', 'bounds': [lower, 4]}


def warm_start(candidate, gap=None):
    starts, previous = {}, 0.
    for goal in candidate.goals.get_items():
        if gap is None:
            starts[goal.name] = previous
            previous += goal.duration_s
        elif goal.kind == 'science_scan':
            starts[goal.name] = 1. + (goal.duration_s + gap) * goal.parameters['scan_index']
            starts[goal.parameters['service_goal_id']] = starts[goal.name] - 1.
        elif goal.kind == 'calibration_scan':
            last = candidate.goals.get(goal.parameters['calibrates_goal_ids'][-1])
            starts[goal.parameters['service_goal_id']] = starts[last.name] + last.duration_s
            starts[goal.name] = starts[goal.parameters['service_goal_id']] + 1.
    return check_schedule(ScheduleCandidate(name='literal-start', scenario=candidate.scenario.clone(),
        goals=candidate.goals.clone(), actions=[Action(name=g.name, goal_id=g.name, target_id=g.target_id,
            kind=g.kind, start_s=starts[g.name], duration_s=g.duration_s, resources=g.resources,
            parameters=deepcopy(g.parameters)) for g in candidate.goals.get_items()]))


@pytest.mark.parametrize('count', [1, 2, 3, 4])
def test_count_changes_goal_graph_and_preserves_triplet_contract(count):
    source = intent()
    original = source.to_dict()
    codec = DecisionCodec(source, [count_spec(source)])
    candidate = codec.decode([count])
    restored = ExperimentIntent.from_dict(json.loads(json.dumps(candidate.to_dict())))
    assert restored.to_dict() == candidate.to_dict() and source.to_dict() == original
    goals = candidate.goals.get_items()
    assert sum(g.kind == 'science_scan' for g in goals) == count
    assert sum(g.kind == 'calibration_scan' for g in goals) == count // 3
    assert sum(g.kind == 'service_scan' for g in goals) == count + count // 3
    for goal in goals:
        if goal.kind == 'science_scan' and goal.parameters['scan_index'] >= 3 * (count // 3):
            assert 'calibration_goal_id' not in goal.parameters
    candidate.initial_schedule = warm_start(candidate)
    require_checked(candidate.initial_schedule)
    plan = GdsScheduler(TwinFixture()).plan(candidate)
    assert plan.status == 'FEASIBLE', [v.to_dict() for v in plan.violations]
    actual = codec.repaired([count + .1], PlanEvaluation(name='actual', schedule=plan, feasible=True))
    assert actual.tolist() == [count]
    selection = plan.repaired_decisions['svlbi_batch_counts'][count_spec(source)['goal_id']]
    assert selection['count'] == count and selection['pool_size'] == 4


@pytest.mark.parametrize('count', [1, 3])
def test_structure_is_independent_of_variable_order_and_marks_unused_gap(count):
    source = intent()
    specs = [count_spec(source), *variables(source)]
    first = DecisionCodec(source, specs).decode([count, 12., 20.])
    second = DecisionCodec(source, specs[::-1]).decode([20., 12., count])
    assert first.goals.to_dict() == second.goals.to_dict()
    assert first.scenario.to_dict() == second.scenario.to_dict()
    activity = {row['kind']: row for row in first.decisions['l1_variable_activity']}
    assert activity['svlbi_gap_duration']['status'] == ('INACTIVE' if count == 1 else 'ACTIVE')
    if count == 1:
        assert activity['svlbi_gap_duration']['reason']
        assert not any(rule.get('generated_svlbi_gap') for rule in first.scenario.config['constraints'])
    first.initial_schedule = warm_start(first, gap=20.)
    plan = GdsScheduler(TwinFixture()).plan(first)
    assert plan.status == 'FEASIBLE'
    assert DecisionCodec(source, specs).repaired([count, 12., 20.],
        PlanEvaluation(name='result', schedule=plan, feasible=True)).tolist() == [count, 12., 20.]


@pytest.mark.parametrize('damage', ['critical', 'foreign_rule', 'modified_sequence', 'foreign_procedure', 'other_variable'])
def test_protected_or_foreign_dependencies_are_not_silently_removed(damage):
    source = intent()
    scans = [g for g in source.goals.get_items() if g.kind == 'science_scan']
    specs = [count_spec(source)]
    if damage == 'critical':
        scans[-1].parameters['critical'] = True
    elif damage == 'foreign_rule':
        source.scenario.config['constraints'].append({'name': 'user-deadline', 'kind': 'hard',
            'owner': 'user', 'expression': {'kind': 'formula', 'goal_ids': [scans[-1].name], 'source': 'duration > 0'}})
    elif damage == 'modified_sequence':
        source.scenario.config['constraints'][-2]['expression']['min_gap_s'] = 1.
    elif damage == 'foreign_procedure':
        extra = scans[-1].clone()
        extra.name = 'separate-goal'
        extra.parameters = {'requires': scans[-1].name}
        source.goals.add(extra)
    else:
        specs.append({'kind': 'preferred_start', 'goal_id': scans[-1].name, 'bounds': [0., 100.]})
    before = source.to_dict()
    with pytest.raises(PlannerError, match='LOCKED_PLAN|DECISION_REFERENCED_GOAL|DECISION_INVALID'):
        DecisionCodec(source, specs)
    assert source.to_dict() == before


def test_warm_start_and_user_rules_survive_with_fresh_check_required():
    source = intent()
    source.initial_schedule = warm_start(source)
    source.scenario.config['constraints'].append({'name': 'retained-user-rule', 'kind': 'hard',
        'owner': 'user', 'expression': {'kind': 'formula', 'source': 'duration > 0',
        'goal_ids': [count_spec(source)['goal_id']]}})
    candidate = DecisionCodec(source, [count_spec(source)]).decode([2])
    assert candidate.initial_schedule.status == 'DRAFT' and candidate.initial_schedule.checked_hash is None
    assert len(candidate.initial_schedule.actions) == 4
    assert candidate.scenario.config['constraints'][-1]['name'] == 'retained-user-rule'
    assert source.initial_schedule.status == 'FEASIBLE'


@pytest.mark.parametrize('damage', ['missing', 'kind', 'index'])
def test_partial_or_missing_realized_batch_cannot_be_reported_as_selected_count(damage):
    source = intent()
    codec = DecisionCodec(source, [count_spec(source)])
    candidate = codec.decode([3])
    plan = warm_start(candidate)
    if damage == 'missing':
        plan.actions = plan.actions[:-1]
    else:
        scan = next(a for a in plan.actions if a.kind == 'science_scan')
        if damage == 'kind': scan.kind = 'point'
        else: scan.parameters['scan_index'] = 100
    with pytest.raises(PlannerError, match='REPAIRED_DECISION_MISSING'):
        codec.repaired([3], PlanEvaluation(name='invalid', schedule=plan, feasible=True))


def test_count_preserves_multiday_window_ownership_and_other_batches():
    """Only window allocation/JSON is checked; no multiday physics is executed."""
    from scenarios.test_svlbi_windows import session
    from mission_planner.plugins.outer.svlbi import allocate_session
    source = session()
    anchor = next(g.name for g in source.goals.get_items() if g.kind == 'science_scan' and g.name.startswith('second-'))
    spec = {'kind': 'svlbi_scan_count', 'goal_id': anchor, 'type': 'int', 'bounds': [1, 3]}
    first = deepcopy(source.scenario.config['session_windows'][0])
    candidate = DecisionCodec(source, [spec]).decode([1])
    windows = candidate.scenario.config['session_windows']
    assert windows[0] == first and len(windows[1]['goal_ids']) == 2
    assert len(source.scenario.config['session_windows'][1]['goal_ids']) == 8
    allocation = allocate_session(candidate, windows)
    assert len(allocation.windows) == 3
    assert all((row['start_s'], row['end_s']) == (original['start_s'], original['end_s'])
               for row, original in zip(windows, source.scenario.config['session_windows'], strict=True))


@pytest.mark.parametrize('mutation', ['float_type', 'noninteger_bounds', 'zero', 'beyond_pool', 'duplicate', 'optional'])
def test_invalid_count_domains_are_rejected_before_solver(mutation):
    source = intent()
    spec = count_spec(source)
    specs = [spec]
    if mutation == 'float_type': spec['type'] = 'float'
    elif mutation == 'noninteger_bounds': spec['bounds'] = [1., 4.]
    elif mutation == 'zero': spec['bounds'][0] = 0
    elif mutation == 'beyond_pool': spec['bounds'][1] = 5
    elif mutation == 'duplicate': specs.append(dict(spec))
    else: source.goals.get(spec['goal_id']).optional = True
    with pytest.raises(PlannerError, match='DECISION_INVALID'):
        DecisionCodec(source, specs)


def test_quantized_count_and_inactive_gap_reuse_same_evaluation(tmp_path):
    source = intent()
    source.scenario.config['objectives'] = [{'name': 'time', 'source': 'planning',
        'metric': 'scheduled_time_s', 'direction': 'max', 'unit': 's'}]
    specs = [count_spec(source), *variables(source)]
    codec = DecisionCodec(source, specs)
    first, second = codec.decode([1.1, 12., 5.]), codec.decode([1.2, 12., 20.])
    assert first.to_dict() == second.to_dict()
    calls = []
    def evaluate(candidate):
        calls.append(candidate.name)
        schedule = warm_start(candidate)
        return PlanEvaluation(name='literal', schedule=schedule, feasible=True,
                              objectives={'time': 12.}, objective_units={'time': 's'})
    cache = EvaluationCache(tmp_path, versions={'test_contract': 1})
    assert cache.evaluate(first, evaluate)[1] == cache.evaluate(second, evaluate)[1]
    assert len(calls) == 1


def test_outer_search_records_infeasible_counts_and_reuses_quantized_candidates(tmp_path):
    source = intent()
    source.scenario.horizon_s = 25.
    for goal in source.goals.get_items():
        goal.windows = [TimeWindow(name='short', start_s=0., end_s=25.)]
    source.scenario.config['gds'] = {'iterations': 10, 'restarts': 1, 'repair_steps': 5}
    source.scenario.config['objectives'] = [{'name': 'time', 'source': 'planning',
        'metric': 'scheduled_time_s', 'direction': 'max', 'unit': 's'}]
    calls = []
    def evaluate(candidate):
        count = sum(g.kind == 'science_scan' for g in candidate.goals.get_items())
        calls.append(count)
        if count <= 2:
            candidate.initial_schedule = warm_start(candidate)
        schedule = GdsScheduler(TwinFixture()).plan(candidate)
        feasible = schedule.status == 'FEASIBLE'
        return PlanEvaluation(name='literal', schedule=schedule, feasible=feasible,
            objectives={'time': sum(a.duration_s for a in schedule.actions if a.kind == 'science_scan')} if feasible else {},
            objective_units={'time': 's'})
    result = OuterOptimizer(version_provider=lambda: {'test_contract': 1}).optimize(source, [count_spec(source)],
        evaluate, tmp_path, generations=1, population=8)
    assert len(calls) <= 4
    history = json.loads((tmp_path / 'checkpoint.json').read_text())['history']
    assert {row[0] for row in history[0]['G']} == {0., 1.}
    assert result['front'] and all(row['objectives']['time'] <= 20. for row in result['front'])
