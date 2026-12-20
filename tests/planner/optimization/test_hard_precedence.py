"""Два действия и дробные секунды; только native таблицы и structural checker."""

import pytest

from planner.domain import BlockPlacement, ConstraintSpec, PlanNode, TimeWindow
from planner.domain.precedence import block_precedences
from planner.domain.plans import require_checked
from planner.errors import PlannerError
from planner.plugins.scheduler.checker import check_schedule
from planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
from planner.plugins.scheduler.window import PlanningWindow
from tests.fixtures.gds_inputs import at, intent, plan


def rule(before='scan-0', after='scan-1', **gap):
    return {'name': 'order', 'kind': 'hard', 'approval_state': 'released',
            'expression': {'kind': 'precedence', 'before': before, 'after': after, **gap}}


def nested(value, constraint):
    actions = plan(value, [0., 3.]).actions
    for i, action in enumerate(actions):
        action.name, action.goal_id = 'a'+str(i), 'local'+str(i)
    child = PlanNode(name='child', level='routine', offset_s=1., actions=actions,
                     constraints=[ConstraintSpec(**constraint)])
    value.blocks = [BlockPlacement(name='placed', start_s=0.,
        node=PlanNode(name='parent', level='block', children=[child]),
        action_map={'child/a0': 'scan-0', 'child/a1': 'scan-1'},
        goal_map={'local0': 'scan-0', 'local1': 'scan-1'})]


@pytest.mark.parametrize('reverse', [False, True])
def test_gap_is_computed_with_physical_duration_not_separately_rounded(reverse):
    value = intent(2)
    before, after = ('scan-1', 'scan-0') if reverse else ('scan-0', 'scan-1')
    value.goals.get(before).duration_s = 2.5
    value.snapshot.config['constraints'] = [rule(before, after, min_gap_s=.5, max_gap_s=.5)]
    compiled = GdsScheduler(physical_checks=False).compile(value)[0].compile()
    for starts, allowed in (([0., 3.], True), ([0., 4.], False), ([0., 2.], False)):
        if reverse:
            starts = list(reversed(starts))
        choices = [next((i for i,p in enumerate(d) if not p.omitted and p.start == t), None)
                   for d,t in zip(compiled.domains, starts)]
        actual = all(i is not None for i in choices) and compiled.evaluate(choices).feasible
        checked = check_schedule(plan(value, starts))
        assert actual is allowed
        assert (checked.status == 'FEASIBLE') is allowed
        if not allowed:
            error = next(v for v in checked.violations if v.code == '0911_PRECEDENCE')
            assert error.activity_ids == [before, after]


def test_native_presence_rule_does_not_allow_after_without_optional_before():
    value = intent(2)
    for goal in value.goals.get_items():
        goal.optional = True
    value.snapshot.config['constraints'] = [rule()]
    compiled = GdsScheduler(physical_checks=False).compile(value)[0].compile()
    omitted = [next(i for i, p in enumerate(d) if p.omitted) for d in compiled.domains]
    assert not compiled.evaluate([omitted[0], at(compiled.domains[1], 4)]).feasible
    assert compiled.evaluate([at(compiled.domains[0], 0), omitted[1]]).feasible
    assert compiled.evaluate(omitted).feasible


def test_nested_relation_translates_ids_and_keeps_block_members_required():
    value = intent(2); value.goals.get('scan-0').duration_s = 2.5
    nested(value, rule('local0', 'local1', min_gap_s=.5, max_gap_s=.5))
    for goal in value.goals.get_items():
        goal.optional = True
    translated = block_precedences(value.snapshot, value.blocks)[0]
    assert translated['expression']['before'] == 'scan-0'
    assert translated['name'] == 'blocks/placed/child:order'
    compiled = GdsScheduler(physical_checks=False).compile(value)[0].compile()
    assert all(not p.omitted for d in compiled.domains for p in d)
    for starts, allowed in (([2., 5.], True), ([2., 6.], False)):
        assert compiled.evaluate([at(d, t) for d, t in zip(compiled.domains, starts)]).feasible is allowed
        candidate = plan(value, starts)
        for action in candidate.actions:
            action.block_id = 'placed'
        assert (check_schedule(candidate).status == 'FEASIBLE') is allowed
    value.decisions['omit_goal_ids'] = ['scan-0']
    with pytest.raises(PlannerError, match='GOAL_OMISSION_FORBIDDEN'):
        GdsScheduler(physical_checks=False).compile(value)


@pytest.mark.parametrize('is_nested', [False, True])
@pytest.mark.parametrize('selected,window,starts,gap', [
    ('scan-1', (4., 10.), [0., 4.], 1.5), ('scan-0', (0., 6.), [3., 8.], 2.5)])
def test_fractional_gap_to_immutable_neighbor_does_not_lose_allowed_start(is_nested, selected, window, starts, gap):
    value = intent(2)
    value.goals.get('scan-0').duration_s = 2.5
    value.goals.get(selected).duration_s = 2.5
    if is_nested:
        nested(value, rule('local0', 'local1', min_gap_s=gap, max_gap_s=gap))
    else:
        value.snapshot.config['constraints'] = [rule(min_gap_s=gap, max_gap_s=gap)]
    context = PlanningWindow.prepare(plan(value, starts), *window, [selected])
    compiled = GdsScheduler(physical_checks=False).compile(value, window=context)[0].compile()
    assert {p.start + window[0] for p in compiled.domains[0]} == {starts[int(selected[-1])]}


@pytest.mark.parametrize('patch', [
    {'min_gap_s': True}, {'min_gap_s': -1}, {'min_gap_s': float('nan')},
    {'max_gap_s': None}, {'max_gap_s': -1}, {'min_gap_s': 2., 'max_gap_s': 1.},
    {'before': 'unknown'}, {'after': 'scan-0'}, {'unused': 3}])
def test_bad_contract_is_rejected_before_search_and_by_manual_checker(patch):
    value = intent(2); constraint = rule(); constraint['expression'].update(patch)
    value.snapshot.config['constraints'] = [constraint]
    with pytest.raises(PlannerError, match='PRECEDENCE_INVALID'):
        GdsScheduler(physical_checks=False).compile(value)
    assert any(v.code == '0912_PRECEDENCE_INVALID' for v in check_schedule(plan(value, [0., 4.])).violations)


@pytest.mark.parametrize('is_nested', [False, True])
@pytest.mark.parametrize('invalid,code', [({'units': {'min_gap_s': 'min'}}, '0228_CONSTRAINT_UNITS'),
                                        ({'approval_state': 'draft'}, '0229_CONSTRAINT_UNRELEASED')])
def test_units_and_release_checked_in_both_scopes(is_nested, invalid, code):
    value = intent(2); value.snapshot.sandbox = False
    constraint = rule('local0', 'local1') if is_nested else rule()
    constraint.update(invalid)
    if is_nested:
        nested(value, constraint)
    else:
        value.snapshot.config['constraints'] = [constraint]
    with pytest.raises(PlannerError, match=code):
        GdsScheduler(physical_checks=False).compile(value)
    assert any(v.code == code for v in check_schedule(plan(value, [0., 4.])).violations)


def test_prefix_future_relation_is_vacuous_but_bad_original_id_is_not_hidden():
    value = intent(2); value.snapshot.config['constraints'] = [rule()]
    context = PlanningWindow.prepare(plan(value, [0., 6.]), 4., 10., ['scan-1'])
    assert context.prefix().snapshot.config['constraints'] == []
    assert check_schedule(context.prefix()).status == 'FEASIBLE'
    assert context.source.snapshot.config['constraints'] == [rule()]
    context.source.snapshot.config['constraints'][0]['expression']['before'] = 'missing'
    with pytest.raises(PlannerError, match='PRECEDENCE_INVALID'):
        context.prefix()


def test_physical_window_end_and_empty_discrete_window():
    value = intent()
    goal = value.goals.get('scan-0')
    solver = GdsScheduler(physical_checks=False)
    for duration in (2.5, 1.3):
        goal.duration_s = duration
        goal.windows = [TimeWindow(name='fraction', start_s=1., end_s=1. + duration)]
        assert check_schedule(plan(value, [1.])).status == 'FEASIBLE'
        compiled = solver.compile(value)[0].compile()
        assert [p.start for p in compiled.domains[0]] == [1]
    goal.duration_s = 2.5
    goal.windows = [TimeWindow(name='no-grid-point', start_s=1.1, end_s=3.6)]
    with pytest.raises(PlannerError, match='GOAL_WINDOW_EMPTY'):
        GdsScheduler(physical_checks=False).compile(value)


def test_old_receipt_requires_recheck_and_new_native_plan_has_receipt():
    value = intent(2); value.goals.get('scan-0').duration_s = 2.5
    value.snapshot.config['constraints'] = [rule(min_gap_s=.5, max_gap_s=.5)]
    result = GdsScheduler(physical_checks=False).plan(value)
    assert result.status == 'FEASIBLE'
    require_checked(result)
    assert result.diagnostics['precedence_constraints']['snapshot_rule_count'] == 1
    result.diagnostics.pop('precedence_constraints')
    with pytest.raises(PlannerError, match='PLAN_RECHECK_REQUIRED'):
        require_checked(result)


def test_optional_predecessor_cannot_be_omitted_before_preserved_suffix():
    value = intent(2); value.goals.get('scan-0').optional = True
    value.snapshot.config['constraints'] = [rule()]
    context = PlanningWindow.prepare(plan(value, [0., 8.]), 0., 6., ['scan-0'])
    compiled = GdsScheduler(physical_checks=False).compile(value, window=context)[0].compile()
    assert compiled.domains[0] and all(not p.omitted for p in compiled.domains[0])
    value.decisions['omit_goal_ids'] = ['scan-0']
    with pytest.raises(PlannerError, match='GOAL_OMISSION_FORBIDDEN'):
        GdsScheduler(physical_checks=False).compile(value, window=context)


@pytest.mark.parametrize("visibility_starts_at", [0., 1.])
def test_new_catalogue_places_a_reversed_chain_without_user_start_times(monkeypatch, visibility_starts_at):
    import gds

    value = intent(3)
    for goal in value.goals.get_items():
        goal.windows = []
    if visibility_starts_at:
        value.goals.get('scan-2').windows = [TimeWindow(name='visible',
            start_s=visibility_starts_at, end_s=value.snapshot.horizon_s)]
    value.snapshot.config['constraints'] = [
        rule('scan-2', 'scan-1', max_gap_s=0.),
        dict(rule('scan-1', 'scan-0', max_gap_s=0.), name='next'),
    ]
    original = gds.solve_gds
    captured = []
    def solve(problem, options, initial=()):
        captured.extend(problem.placement(i, choice).start for i, choice in enumerate(initial))
        return original(problem, options, initial)
    monkeypatch.setattr(gds, 'solve_gds', solve)
    result = GdsScheduler(physical_checks=False).plan(value)
    assert captured == []
    starts = {a.goal_id: a.start_s for a in result.actions}
    assert starts['scan-0'] == starts['scan-1'] + 2 == starts['scan-2'] + 4
    assert starts['scan-2'] >= visibility_starts_at
    assert result.status == 'FEASIBLE'
    assert all(row['size'] > 1 for row in result.diagnostics['gds_search_view']['goals'])
    assert 'network' not in result.diagnostics['gds_search_view']


def test_gds_keeps_service_adjacent_to_its_scan_with_an_independent_calibrator():

    value = intent(3)
    for goal in value.goals.get_items():
        goal.windows = []
    rules = [rule('scan-0', 'scan-2', max_gap_s=0.)]
    value.snapshot.config['constraints'] = rules
    result = GdsScheduler(physical_checks=False).plan(value)
    actions = {a.goal_id:a for a in result.actions}
    assert result.status == 'FEASIBLE' and len(actions) == 3
    assert actions['scan-0'].get_end_s() == actions['scan-2'].start_s


def test_new_catalogue_uses_checked_antenna_motion_before_the_first_exposure(monkeypatch):
    import gds
    from tests.fixtures.antenna import demo_intent

    value = demo_intent(scan_count=2)
    for goal in value.goals.get_items():
        goal.windows = []
    value.decisions = {}
    original = gds.solve_gds
    initial_starts = []
    def solve(problem, options, initial=()):
        initial_starts.extend(problem.placement(i, choice).start for i, choice in enumerate(initial))
        return original(problem, options, initial)
    monkeypatch.setattr(gds, 'solve_gds', solve)
    from planner.plugins.training.graph_transformer.evaluation.benchmark import CountingTwin
    from planner.plugins.twin.antenna.antennaarray import AntennaTwin
    twin = AntennaTwin()
    result = GdsScheduler(twin=twin).plan(value)
    counted = GdsScheduler(twin=CountingTwin(twin)).plan(value)
    assert [a.to_dict() for a in counted.actions] == [a.to_dict() for a in result.actions]
    assert initial_starts == []
    assert min(a.start_s for a in result.actions) > 0
    assert result.status == 'FEASIBLE'
    assert any(part['kind'] == 'transition' and part['physical_duration_s'] > 0
               for part in result.diagnostics['segments'])


def test_selected_antenna_twin_supplies_station_slew_durations(monkeypatch):
    from planner.plugins.twin.antenna.antennaarray import AntennaTwin
    from tests.fixtures.antenna import demo_intent

    twin = AntennaTwin()
    recorded = []
    original = twin.station_transition
    def track(*args, **kwargs):
        motion = original(*args, **kwargs)
        recorded.append(motion['duration_s'])
        return motion
    monkeypatch.setattr(twin, 'station_transition', track)
    result = GdsScheduler().with_twin(twin).plan(demo_intent(scan_count=1))
    assert result.status == 'FEASIBLE'
    assert any(part['kind'] == 'transition' and part['physical_duration_s'] in recorded
               for part in result.diagnostics['segments'])


def test_order_only_policy_uses_physical_placement_for_a_free_horizon():
    from planner.domain import DynamicConstraintFeedback
    value = intent(2)
    for goal in value.goals.get_items():
        goal.windows = []
    proposal = plan(value, [2., 0.])
    proposal.actions.reverse()
    proposal.provenance['action_schema'] = 'goal-order-1.0'
    scheduler = GdsScheduler(physical_checks=False)
    result = scheduler.repair(proposal, DynamicConstraintFeedback(name='model'))
    assert result.status == 'FEASIBLE'
    assert result.diagnostics['solver_calls'] == ['solve_gds']
    assert [a.goal_id for a in sorted(result.actions, key=lambda a: a.start_s)] == ['scan-1', 'scan-0']
