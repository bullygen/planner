"""Точные таблицы на 1–2 действиях; без SOAP, науки, каталогов и нагрузки."""

import math
from types import SimpleNamespace

import gds
import pytest

from planner.domain import Action, BlockPlacement, ConstraintSpec, PlanNode, ScheduleCandidate, TimeWindow
from planner.domain.preferences import bind_preference, preference_report, soft_preferences
from planner.errors import PlannerError
from planner.plugins.scheduler.checker import check_schedule
from planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
from planner.plugins.scheduler.window import PlanningWindow
from tests.fixtures.antenna import demo_intent


def rule(kind='suitability', **fields):
    return {'name': 'prefer', 'kind': 'soft', 'approval_state': 'released', 'units': {'suitability': '1'},
            'expression': {'kind': kind, **fields}}


def intent(count=1):
    value = demo_intent(scan_count=count)
    value.decisions = {}
    value.scenario.horizon_s = 10.
    value.scenario.time_quantum_s = 1.
    value.scenario.config['scan_duration_range_s'] = [1., 10.]
    value.scenario.config['gds'] = {'iterations': 10, 'restarts': 3, 'repair_steps': 5}
    for goal in value.goals.get_items():
        goal.duration_s = 2.
        goal.windows = [TimeWindow(name='tiny', start_s=0., end_s=10.)]
    return value


def plan(value, starts):
    actions = [Action(name=goal.name, goal_id=goal.name, kind=goal.kind, target_id=goal.target_id,
                      resources=goal.resources, duration_s=goal.duration_s, start_s=start, parameters=goal.parameters)
               for goal, start in zip(value.goals.get_items(), starts)]
    return ScheduleCandidate(name='tiny-plan', scenario=value.scenario, goals=value.goals, blocks=value.blocks, actions=actions)


def at(domain, start):
    return next(i for i, p in enumerate(domain) if not p.omitted and p.start == start)


def test_native_placement_preference_is_not_averaged_over_duration():
    value = intent()
    value.scenario.config['constraints'] = [rule(goal_ids=['scan-0'], source='1 / (1 + abs(start - 3))')]
    problem, _ = GdsScheduler(physical_checks=False).compile(value)
    compiled = problem.compile()
    for start in (0, 2, 3, 5):
        result = compiled.evaluate([at(compiled.domains[0], start)])
        checked = check_schedule(plan(value, [start]))
        expected = math.log(1 + abs(start - 3))
        assert result.feasible and checked.status == 'FEASIBLE'
        assert result.objectives[3] == pytest.approx(expected)
        assert checked.diagnostics['soft_constraints']['negative_log_suitability'] == pytest.approx(expected)
    # При усреднении по двум слотам start=3 не давал бы нулевую потерю.
    assert compiled.domains[0][at(compiled.domains[0], 3)].log_suitability == 0.


def test_false_predicate_is_reported_but_does_not_remove_legal_slots():
    value = intent()
    value.scenario.config['constraints'] = [rule('formula', goal_ids=['scan-0'], source='start >= 8', unsatisfied_suitability=.2)]
    compiled = GdsScheduler(physical_checks=False).compile(value)[0].compile()
    assert {p.start for p in compiled.domains[0]} == set(range(9))
    checked = check_schedule(plan(value, [0]))
    assert checked.status == 'FEASIBLE' and not checked.violations
    row = checked.diagnostics['soft_constraints']['rules'][0]
    assert row['penalized_count'] == row['evaluated_count'] == 1
    assert row['negative_log_suitability'] == pytest.approx(-math.log(.2))


def test_hard_constraint_is_never_compensated_by_preferences():
    value = intent()
    value.scenario.config['constraints'] = [rule(goal_ids=['scan-0'], source='1'),
        {'kind': 'hard', 'expression': {'kind': 'formula', 'source': 'start >= 4'}}]
    checked = check_schedule(plan(value, [0]))
    assert checked.status == 'INFEASIBLE'
    assert any(v.code == '0240_CUSTOM_CONSTRAINT' for v in checked.violations)


@pytest.mark.parametrize('starts,expected', [([0., 4.], 0.), ([4., 0.], -math.log(.25)), ([0., 2.], -math.log(.25))])
def test_pair_preference_matches_native_and_checker(starts, expected):
    value = intent(2)
    value.scenario.config['constraints'] = [rule('precedence', before='scan-0', after='scan-1',
        min_gap_s=2., max_gap_s=3., unsatisfied_suitability=.25)]
    compiled = GdsScheduler(physical_checks=False).compile(value)[0].compile()
    result = compiled.evaluate([at(domain, start) for domain, start in zip(compiled.domains, starts)])
    checked = check_schedule(plan(value, starts))
    assert result.feasible and checked.status == 'FEASIBLE'
    assert result.objectives[3] == pytest.approx(expected)
    assert checked.diagnostics['soft_constraints']['negative_log_suitability'] == pytest.approx(expected)


@pytest.mark.parametrize('selected,window,starts', [(['scan-1'], (3., 10.), [0., 4.]), (['scan-0'], (0., 6.), [0., 8.])])
def test_window_preferences_include_immutable_neighbor_without_hardening(selected, window, starts):
    value = intent(2)
    value.scenario.config['constraints'] = [rule('precedence', before='scan-0', after='scan-1',
        min_gap_s=2., max_gap_s=2., unsatisfied_suitability=.1)]
    original = plan(value, starts)
    context = PlanningWindow.prepare(original, *window, selected)
    compiled = GdsScheduler(physical_checks=False).compile(value, window=context)[0].compile()
    domain = compiled.domains[0]
    # Мягкое правило не сужает окно; стоимость учитывает настоящее внешнее время.
    assert len(domain) > 1
    for p in domain:
        global_start = context.start_s + p.start
        actual = starts.copy(); actual[int(selected[0][-1])] = global_start
        expected = 0. if actual[1] - (actual[0] + 2.) == 2. else -math.log(.1)
        assert compiled.evaluate([at(domain, p.start)]).objectives[3] == pytest.approx(expected)
        report = preference_report(soft_preferences(value.scenario, value.goals.get_items()), plan(value, actual).actions)
        assert report['negative_log_suitability'] == pytest.approx(expected)


def test_absent_optional_goal_makes_pair_inapplicable():
    value = intent(2)
    value.goals.get('scan-1').optional = True
    value.scenario.config['constraints'] = [rule('precedence', before='scan-0', after='scan-1', unsatisfied_suitability=.1)]
    checked = check_schedule(plan(value, [0.]))
    assert checked.status == 'FEASIBLE'
    row = checked.diagnostics['soft_constraints']['rules'][0]
    assert row['evaluated_count'] == 0 and row['not_applicable_count'] == 1
    assert row['negative_log_suitability'] == 0.
    compiled = GdsScheduler(physical_checks=False).compile(value)[0].compile()
    omitted = next(i for i, p in enumerate(compiled.domains[1]) if p.omitted)
    assert compiled.evaluate([at(compiled.domains[0], 0), omitted]).objectives[3] == 0.


def test_nested_block_rule_uses_local_time_and_global_goal_id():
    from planner.domain.hierarchy import validate_node
    action = Action(name='local-action', goal_id='local-goal', kind='science_scan', target_id='x',
                    start_s=2., duration_s=2., resources=['A'])
    soft = ConstraintSpec(**rule('formula', goal_ids=['local-goal'], source='start == 2', unsatisfied_suitability=.3))
    child = PlanNode(name='child', level='routine', offset_s=4., actions=[action], constraints=[soft])
    parent = PlanNode(name='parent', level='block', children=[child])
    validate_node(parent)
    placement = BlockPlacement(name='placed', node=parent, start_s=10.,
        action_map={'child/local-action': 'global-action'}, goal_map={'local-goal': 'global-goal'})
    scenario = intent().scenario
    rules = soft_preferences(scenario, [SimpleNamespace(name='global-goal')], [placement])
    actual = action.clone(); actual.name, actual.goal_id, actual.start_s = 'global-action', 'global-goal', 16.
    report = preference_report(rules, [actual])
    assert report['negative_log_suitability'] == 0.
    actual.start_s = 17.
    assert preference_report(rules, [actual])['negative_log_suitability'] == pytest.approx(-math.log(.3))
    assert 'blocks/placed/child' in report['rules'][0]['constraint_ref']


@pytest.mark.parametrize('source', ['0', '-1', '2', 'True', '1 / 0', '__import__("os")', 'parameters["missing"]'])
def test_invalid_score_cannot_silently_forbid_a_placement(source):
    value = intent()
    value.scenario.config['constraints'] = [rule(goal_ids=['scan-0'], source=source)]
    with pytest.raises(PlannerError, match='SOFT_EXPRESSION_INVALID'):
        GdsScheduler(physical_checks=False).compile(value)[0].compile()
    checked = check_schedule(plan(value, [0.]))
    assert checked.status == 'INFEASIBLE' and any(v.code == '1236_SOFT_EXPRESSION_INVALID' for v in checked.violations)


@pytest.mark.parametrize('change,code', [({'expression': {'kind': 'unknown'}}, '0230_CONSTRAINT_UNSUPPORTED'),
    ({'units': {'suitability': 's'}}, '1235_SOFT_CONSTRAINT_UNITS'),
    ({'expression': {'kind': 'formula', 'source': 'True', 'goal_ids': ['scan-0']}}, '1234_SOFT_CONSTRAINT_INVALID'),
    ({'expression': {'kind': 'suitability', 'source': '1', 'goal_ids': ['missing']}}, '1234_SOFT_CONSTRAINT_INVALID'),
    ({'expression': {'kind': 'suitability', 'source': '1'}}, '1234_SOFT_CONSTRAINT_INVALID'),
    ({'expression': {'kind': 'suitability', 'source': '1', 'goal_ids': ['scan-0'], 'unused': 1}}, '1234_SOFT_CONSTRAINT_INVALID')])
def test_bad_soft_contract_rejected_before_native_grid(change, code):
    value = intent()
    value.scenario.config['constraints'] = [rule(goal_ids=['scan-0'], source='1') | change]
    with pytest.raises(PlannerError, match=code):
        GdsScheduler(physical_checks=False).compile(value)
    assert any(v.code == code for v in check_schedule(plan(value, [0.])).violations)


def test_production_release_and_empty_rule_removal_are_explicit():
    raw = rule(goal_ids=['a'], source='1'); raw['approval_state'] = 'draft'
    with pytest.raises(PlannerError, match='CONSTRAINT_UNRELEASED'):
        bind_preference(raw, {'a': 'a'}, reference='x', sandbox=False)
    value = intent(); value.scenario.config['constraints'] = [rule(goal_ids=['scan-0'], source='.5')]
    checked = check_schedule(plan(value, [0.])); checked.scenario.config['constraints'] = []
    assert 'soft_constraints' not in check_schedule(checked).diagnostics


def test_l1_planning_metric_uses_current_actions_not_cached_diagnostics():
    from planner.operations.workflow import objective_values
    value = intent()
    value.scenario.config['constraints'] = [rule(goal_ids=['scan-0'], source='1/(1+start)')]
    value.scenario.config['objectives'] = [{'name': 'preferences', 'source': 'planning',
        'metric': 'negative_log_suitability', 'unit': '1', 'direction': 'min'}]
    candidate = plan(value, [2.]); candidate.diagnostics['soft_constraints'] = {'negative_log_suitability': -999}
    assert objective_values(candidate, None, None)['preferences'] == pytest.approx(math.log(3))


def test_formula_cache_does_not_reuse_parameter_values():
    from planner.domain.rules.expressions import evaluate_expression
    assert evaluate_expression('start + parameters["x"]', {'start': 1., 'parameters': {'x': 2.}}) == 3.
    assert evaluate_expression('start + parameters["x"]', {'start': 8., 'parameters': {'x': 3.}}) == 11.


def test_native_api_validation_and_omission():
    problem = gds.Problem(2); resource = gds.Resource(); resource.name = 'fixture'; problem.add_resource(resource)
    action, mode = gds.Action(), gds.Mode(); action.name='x'; mode.resource=0; mode.duration=1.
    action.modes=[mode]; action.optional=True; problem.add_action(action)
    calls=[]
    problem.add_placement_suitability(0, lambda placement: calls.append(placement.omitted) or .5)
    assert len(problem.compile().domains[0]) == 3 and calls == [False, False]
    with pytest.raises(ValueError): problem.add_placement_suitability(2, lambda p: 1.)


def test_native_search_prefers_the_only_maximum_on_a_tiny_domain():
    value = intent()
    value.scenario.config['constraints'] = [rule(goal_ids=['scan-0'], source='exp(-abs(start-3))')]
    result = GdsScheduler(physical_checks=False).plan(value)
    assert result.status == 'FEASIBLE'
    assert result.actions[0].start_s == 3.
    assert result.diagnostics['soft_constraints']['negative_log_suitability'] == 0.


def test_prefix_keeps_only_applicable_preferences_after_validating_full_source():
    value = intent(2)
    rules = [rule(goal_ids=['scan-0', 'scan-1'], source='.5'),
             rule('precedence', before='scan-0', after='scan-1', unsatisfied_suitability=.1)]
    value.scenario.config['constraints'] = rules
    original = plan(value, [0., 6.])
    context = PlanningWindow.prepare(original, 4., 10., ['scan-1'])
    prefix = context.prefix()
    assert check_schedule(prefix).status == 'FEASIBLE'
    assert len(prefix.scenario.config['constraints']) == 1
    assert prefix.scenario.config['constraints'][0]['expression']['goal_ids'] == ['scan-0']
    assert original.scenario.config['constraints'][0]['expression']['goal_ids'] == ['scan-0', 'scan-1']
    context.source.scenario.config['constraints'][0]['expression']['goal_ids'].append('unknown')
    with pytest.raises(PlannerError, match='SOFT_CONSTRAINT_INVALID'):
        context.prefix()


def test_old_checked_plan_without_preference_report_requires_recheck():
    from planner.domain.plans import require_checked
    value = intent()
    value.scenario.config['constraints'] = [rule(goal_ids=['scan-0'], source='.5')]
    checked = check_schedule(plan(value, [0.]))
    require_checked(checked)
    checked.diagnostics.pop('soft_constraints')
    with pytest.raises(PlannerError, match='PLAN_RECHECK_REQUIRED'):
        require_checked(checked)


def test_preview_reschedule_compares_the_whole_draft_without_changing_the_result():
    from planner import authoring
    value = intent(2)
    value.scenario.config['constraints'] = [
        rule(goal_ids=['scan-0'], source='1 / (1 + abs(start - 2))'),
        dict(rule('precedence', before='scan-0', after='scan-1', min_gap_s=2.,
                  unsatisfied_suitability=.25), name='gap')]
    original = check_schedule(plan(value, [0., 6.]))
    saved = original.to_dict()
    changes = [{'action_id':'scan-1', 'patch':{'start_s':4., 'locked':True}},
               {'action_id':'scan-0', 'patch':{'start_s':3.}}]
    report = authoring.preview_reschedule(original, action_id='scan-0', changes=changes)
    rows = {r['start_s']:r for r in report['starts']}
    assert report['original']['suitability'] == pytest.approx(1/3)
    assert rows[2.]['suitability'] == .25 and not rows[2.]['conflicts']
    assert [r['value'] for r in rows[3.]['rules']] == [.5, .25]
    assert set(rows[3.]['conflicts'][0]['actions']) == {'scan-0', 'scan-1'}
    assert rows[3.]['conflicts'][0]['interval_s'] == [4., 5.]
    assert rows[6.]['suitability'] == pytest.approx(.05)
    assert original.to_dict() == saved
    original.actions[0].locked = True
    with pytest.raises(PlannerError, match='LOCKED_PLAN'):
        authoring.preview_reschedule(original, action_id='scan-0', changes=changes)
