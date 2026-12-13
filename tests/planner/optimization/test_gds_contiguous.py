"""Eliminating a fixed relative start must preserve every feasible assignment."""
from itertools import product
import gds
import pytest
from planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
from tests.planner.optimization.test_hard_precedence import intent, rule


def test_exactly_adjacent_required_actions_have_the_same_feasible_set():
    from planner.plugins.scheduler.optimization.contiguous import contiguous_problem
    source = intent(3)
    for goal in source.goals.get_items():
        goal.windows = []
    constraints = [rule('scan-0', 'scan-2', max_gap_s=0.)]
    source.scenario.config['constraints'] = constraints
    original, goals = GdsScheduler(physical_checks=False).compile(source)
    compiled = original.compile()
    groups, expand = contiguous_problem(original, compiled, goals, constraints)
    reduced = groups.compile()
    valid = {assignment for assignment in product(*(range(n) for n in compiled.domain_sizes))
             if compiled.evaluate_summary(assignment).feasible}
    mapped = {tuple(expand(reduced.evaluate_summary(choices).placements))
              for choices in product(*(range(n) for n in reduced.domain_sizes))
              if reduced.evaluate_summary(choices).feasible}
    assert len(groups.actions) == 2 and len(valid) > 1 and mapped == valid
    incomplete = reduced.evaluate_summary([-1, 0])
    assert not incomplete.feasible and expand(incomplete.placements).count(-1) == 2


@pytest.mark.parametrize('constraints',[[rule('scan-0','scan-1')],
    [rule('scan-0','scan-1', max_gap_s=0.), dict(rule('scan-0','scan-2',max_gap_s=0.),name='branch')]])
def test_free_gap_or_branch_stays_with_the_original_gds(constraints):
    from planner.plugins.scheduler.optimization.contiguous import contiguous_problem
    source = intent(3)
    source.scenario.config['constraints'] = constraints
    original, goals = GdsScheduler(physical_checks=False).compile(source)
    assert contiguous_problem(original, original.compile(), goals, constraints) is None


def test_invalid_group_order_is_rejected_before_expensive_dynamics():
    from planner.plugins.scheduler.optimization.contiguous import contiguous_problem
    source = intent(3)
    constraints = [rule('scan-0','scan-1', max_gap_s=0.),dict(rule('scan-1','scan-2'),name='next')]
    source.scenario.config['constraints'] = constraints
    original, goals = GdsScheduler(physical_checks=False).compile(source)
    compiled = original.compile()
    class Probe:
        calls = 0
        domain_columns = compiled.domain_columns
        def evaluate_summary(self, assignment):
            self.calls += 1
            return compiled.evaluate_summary(assignment)
    checked = Probe()
    groups, _ = contiguous_problem(original, checked, goals, constraints)
    reduced = groups.compile()
    assert not reduced.evaluate_summary([-1,0]).feasible
    assert checked.calls == 0


def test_ordered_space_ground_scans_are_confirmed_within_the_declared_soap_budget():
    from runpy import run_path
    import json
    from planner import MissionPlanner
    from planner.domain import MissionProject
    sources = run_path('tutorials/scenarios/11_svlbi_image_example.py')
    project = sources['make_project'](intent=sources['make_intent'](file_refs={}))
    # Project snapshots use canonical key order when they are reopened.
    restored = MissionProject.from_dict(json.loads(json.dumps(project.to_dict(), sort_keys=True)))
    with MissionPlanner(restored) as planner:
        from planner.domain import ExperimentIntent
        prepared = planner.prepare(restored.get_item('space-ground-array'))
        reopened = ExperimentIntent.from_dict(json.loads(json.dumps(prepared.to_dict(), sort_keys=True)))
        result = planner.schedule(reopened)
    assert result.status == 'FEASIBLE'
    assert len([a for a in result.actions if a.kind in ('science_scan', 'calibration_scan')]) == 5
    turns = [a for a in result.actions if a.kind == 'slew']
    assert len(turns) == 2 and all(turn.duration_s > 0. for turn in turns)


def test_world_registers_observations_with_their_own_preparations_after_json_round_trip():
    import json
    from runpy import run_path
    from planner import MissionPlanner
    from planner.domain import MissionProject
    code = run_path('tutorials/scenarios/11_svlbi_image_example.py')
    raw = code['make_project'](intent=code['make_intent'](file_refs={}))
    project = MissionProject.from_dict(json.loads(json.dumps(raw.to_dict(), sort_keys=True)))
    world = project.get_item('space-ground-array')
    with MissionPlanner(project) as planner:
        intent = planner.prepare(world)
    expected = []
    for observation in world.data['observations']:
        scan = intent.goals.get(observation['id'])
        expected.extend([scan.parameters['service_goal_id'], scan.name])
    assert list(intent.goals.items) == expected


def test_explicit_native_greedy_places_only_free_starts_of_adjacent_goals():
    source = intent(3)
    source.scenario.config['constraints'] = [rule('scan-0', 'scan-2', max_gap_s=0.)]
    solver = GdsScheduler(physical_checks=False).with_solver_method('greedy')
    result = solver.plan(source)
    assert result.diagnostics.get('contiguous_actions') == ['scan-0 + scan-2', 'scan-1']
    assert result.diagnostics['solver_calls'] == ['greedy'] and result.status == 'FEASIBLE'
    actions = {a.goal_id: a for a in result.actions}
    assert actions['scan-0'].get_end_s() == actions['scan-2'].start_s


def test_adjacent_actions_keep_the_nested_blocks_local_preference():
    from tests.planner.optimization.test_hard_precedence import nested
    from tests.planner.optimization.test_soft_preferences import rule as preference

    source = intent(2)
    nested(source, preference(goal_ids=['local0'], source='1 / (1 + abs(start - 2))'))
    source.scenario.config['constraints'] = [rule(max_gap_s=0.)]
    for goal in source.goals.get_items():
        goal.windows[0].start_s = 1.
    result = GdsScheduler(physical_checks=False).with_solver_method('greedy').plan(source)
    assert result.status == 'FEASIBLE'
    # The child's origin is 1 s. The preferred local start is 2 s.
    assert {a.goal_id: a.start_s for a in result.actions} == {'scan-0': 3., 'scan-1': 5.}
    assert result.diagnostics['soft_constraints']['negative_log_suitability'] == 0.
