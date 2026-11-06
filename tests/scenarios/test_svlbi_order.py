"""Complete-batch source order: GDS, calibration, count composition and prefixes."""
from copy import deepcopy
import itertools
import json

import pytest

from mission_planner.domain import Action, ExperimentIntent, PlanEvaluation, ScheduleCandidate, TimeWindow
from mission_planner.domain.goal_references import rebind_goal_parameters
from mission_planner.domain.plans import require_checked
from mission_planner.errors import PlannerError
from mission_planner.physics.astrometry.geometry import unit_direction
from mission_planner.physics.spacecraft.orientation import attitude_for_target
from mission_planner.plugins.outer.optimization.nsga import DecisionCodec
from mission_planner.plugins.outer.svlbi_structure import _composition
from mission_planner.plugins.scheduler.checker import check_schedule
from mission_planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
from mission_planner.scenarios.svlbi import catalogue_demo_intent, demo_resources
from mission_planner.scenarios.svlbi_order import order_violations, realized_order
from scenarios.test_svlbi_calibration import TwinFixture


def source_batches(count=2):
    source = catalogue_demo_intent()
    scene, config = source.scenario, source.scenario.config
    scene.horizon_s = count * 80.
    config['resources'] = demo_resources(scene.horizon_s)
    config['soap_payload']['simulation']['interval'] = scene.horizon_s
    for station in config['stations']:
        station['availability'] = [[0., scene.horizon_s]]
    original = list(source.goals.get_items())
    rules = deepcopy(config['constraints'])
    for index in range(1, count):
        target = deepcopy(config['sources'][0])
        target['source_id'] = f'source-{index}'
        target['ra_rad'] += .0002 * index
        config['sources'].append(target)
        q = attitude_for_target(unit_direction(target['ra_rad'], target['dec_rad']),
            config['orientation']['telescope_axis_body'], config['orientation']['reference_axis_body'], 0.)
        mapping = {g.name: f'b{index}-' + g.name for g in original}
        for goal in original:
            copied = goal.clone()
            copied.name = mapping[goal.name]
            copied.parameters = rebind_goal_parameters(copied.parameters, mapping, scene)
            if copied.kind == 'science_scan' or copied.parameters.get('services_goal_id') in {
                    mapping[g.name] for g in original if g.kind == 'science_scan'}:
                copied.target_id = target['source_id']
                copied.parameters['target_quaternion_wxyz'] = q
            source.goals.add(copied)
        for rule in rules:
            row = deepcopy(rule)
            row['name'] = f'b{index}-' + row['name']
            for key in ('before', 'after'):
                row['expression'][key] = mapping[row['expression'][key]]
            config['constraints'].append(row)
    for goal in source.goals.get_items():
        goal.windows = [TimeWindow(name='free', start_s=0., end_s=scene.horizon_s)]
        if goal.kind == 'calibration_scan':
            goal.parameters['calibration_request']['source_id'] = 'synthetic-near'
    for contract in config['svlbi_calibration']['contracts'].values():
        contract['windows_s'] = [[0., scene.horizon_s]]
    return source


def variables(source):
    return [{'kind': 'svlbi_batch_priority', 'goal_id': goal.name, 'order_id': 'session',
             'type': 'float', 'bounds': [0., 1.]}
            for goal in source.goals.get_items() if goal.kind == 'science_scan' and goal.parameters['scan_index'] == 0]


def literal_plan(candidate, *, slew_gap_s=12.):
    anchors = candidate.scenario.config['svlbi_batch_order']['session']['anchors']
    actions, start = [], 0.
    previous_attitude = candidate.scenario.config['soap_payload']['spacecraft']['quaternion']
    # Bind a valid catalogue candidate without claiming native attitude dynamics.
    from mission_planner.scenarios.svlbi_calibration import calibration_options
    for goal in candidate.goals.get_items():
        if goal.kind == 'calibration_scan':
            options, _ = calibration_options(candidate.scenario, candidate.goals, goal)
            for key in ('goal', 'service'):
                replacement = options[0][key]
                current = candidate.goals.get(replacement.name)
                current.set({'target_id': replacement.target_id, 'parameters': replacement.parameters,
                             'duration_s': replacement.duration_s, 'windows': replacement.windows})
    for anchor in anchors:
        _, _, by_id, ordered, _ = _composition(candidate, {'kind': 'svlbi_batch_priority', 'goal_id': anchor})
        for name in sorted(ordered, key=ordered.get):
            goal = by_id[name]
            attitude = goal.parameters['target_quaternion_wxyz']
            if previous_attitude is not None and attitude != previous_attitude:
                start += slew_gap_s  # Explicit candidate gap; the scheduler still checks the transition.
            actions.append(Action(name=name, goal_id=name, kind=goal.kind, target_id=goal.target_id,
                start_s=start, duration_s=goal.duration_s, resources=goal.resources, parameters=deepcopy(goal.parameters)))
            start += goal.duration_s
            previous_attitude = attitude
    return check_schedule(ScheduleCandidate(name='literal-batches', scenario=candidate.scenario.clone(),
                                           goals=candidate.goals.clone(), actions=actions))


@pytest.mark.parametrize('priorities', [(0., 1.), (1., 0.)])
def test_permutation_preserves_physical_contracts_and_repaired_order(priorities):
    source = source_batches()
    before = source.to_dict()
    specs = variables(source)
    codec = DecisionCodec(source, specs)
    candidate = codec.decode(priorities)
    assert source.to_dict() == before
    assert candidate.goals.to_dict() == source.goals.to_dict()
    assert ExperimentIntent.from_dict(json.loads(json.dumps(candidate.to_dict()))).to_dict() == candidate.to_dict()
    anchors = [s['goal_id'] for s in sorted(specs, key=lambda s: priorities[specs.index(s)])]
    assert candidate.scenario.config['svlbi_batch_order']['session']['anchors'] == anchors
    assert candidate.decisions['svlbi_target_sequence']['session'] == [source.goals.get(a).target_id for a in anchors]
    candidate.initial_schedule = literal_plan(candidate)
    require_checked(candidate.initial_schedule)
    plan = GdsScheduler(TwinFixture()).plan(candidate)
    require_checked(plan)
    assert realized_order(plan, anchors)[0] == anchors
    assert codec.repaired([.2, .3], PlanEvaluation(name='result', schedule=plan, feasible=True)).tolist() == list(priorities)


def test_all_six_three_source_permutations_and_equivalent_keys():
    source = source_batches(3)
    codec = DecisionCodec(source, variables(source))
    orders = set()
    for keys in itertools.permutations([0., .5, 1.]):
        candidate = codec.decode(keys)
        orders.add(tuple(candidate.scenario.config['svlbi_batch_order']['session']['anchors']))
        require_checked(literal_plan(candidate))
    assert len(orders) == 6
    assert codec.decode([.1, .5, .9]).to_dict() == codec.decode([0., .4, .6]).to_dict()
    tied = codec.decode([.5, .5, .5])
    assert tied.scenario.config['svlbi_batch_order']['session']['anchors'] == sorted(s['goal_id'] for s in variables(source))


def test_actual_order_is_rechecked_even_if_generated_precedence_is_removed():
    from mission_planner.scenarios.svlbi_order import generated_order_rule
    source = source_batches()
    codec = DecisionCodec(source, variables(source))
    plan = literal_plan(codec.decode([0., 1.]))
    anchors = plan.scenario.config['svlbi_batch_order']['session']['anchors']
    plan.scenario.config['constraints'] = [r for r in plan.scenario.config['constraints'] if not generated_order_rule(r)]
    delta = min(a.start_s for a in plan.actions if a.parameters['batch_anchor_goal_id'] == anchors[1])
    for action in plan.actions:
        anchor = action.parameters['batch_anchor_goal_id']
        action.start_s += delta if anchor == anchors[0] else -delta
    assert 'SVLBI_ORDER_CHANGED' in {v.code for v in check_schedule(plan).violations}
    with pytest.raises(PlannerError, match='REPAIRED_DECISION_MISSING'):
        codec.repaired([0., 1.], PlanEvaluation(name='invalid', schedule=plan, feasible=True))


def test_partial_prefix_may_await_future_batches_but_cannot_start_them_early():
    source = source_batches()
    plan = literal_plan(DecisionCodec(source, variables(source)).decode([0., 1.]))
    ordered = sorted(plan.actions, key=lambda a: a.start_s)
    plan.actions = ordered[:3]
    assert not order_violations(plan, allow_pending=True)
    assert {v.code for v in order_violations(plan)} == {'SVLBI_ORDER_INCOMPLETE'}
    plan.actions = ordered[8:9]
    assert {v.code for v in order_violations(plan, allow_pending=True)} == {'SVLBI_ORDER_CHANGED'}


def test_hierarchical_window_defers_only_explicitly_future_batches():
    source = source_batches()
    candidate = DecisionCodec(source, variables(source)).decode([0., 1.])
    plan = literal_plan(candidate)
    row = plan.scenario.config['svlbi_batch_order']['session']
    first, second = row['anchors']
    plan.scenario.profile.scheduler = 'svlbi_windows'
    plan.scenario.config['session_windows'] = [
        {'window_id': 'first', 'start_s': 0., 'end_s': 80., 'quantum_s': 1., 'goal_ids': row['goal_ids'][first]},
        {'window_id': 'second', 'start_s': 80., 'end_s': 160., 'quantum_s': 1., 'goal_ids': row['goal_ids'][second]}]
    plan.scenario.horizon_s = 80.
    plan.actions = [a for a in plan.actions if a.goal_id in row['goal_ids'][first]]
    plan.goals = type(plan.goals)(name='prefix-goals', items={g.name: g for g in plan.goals.get_items()
                                                          if g.name in row['goal_ids'][first]})
    assert not order_violations(plan)
    plan.scenario.horizon_s = 160.
    assert {v.code for v in order_violations(plan)} == {'SVLBI_ORDER_INVALID'}


def test_count_changes_order_boundary_and_finalizers_ignore_registration_order():
    from mission_planner.scenarios.builtin import decision_handlers
    source = source_batches()
    specs = variables(source)
    counts = [{'kind': 'svlbi_scan_count', 'goal_id': s['goal_id'], 'type': 'int', 'bounds': [1, 3]} for s in specs]
    handlers = dict(reversed(list(decision_handlers().items())))
    candidate = DecisionCodec(source, [*specs, *counts], handlers=handlers).decode([1., 0., 1, 2])
    require_checked(literal_plan(candidate))
    assert len(candidate.goals.get_items()) == 6
    assert [record['pool_size'] for record in candidate.decisions['svlbi_batch_counts'].values()] == [3, 3]


def test_reoptimizing_existing_order_regenerates_only_its_owned_boundaries():
    source = source_batches()
    specs = variables(source)
    ordered = DecisionCodec(source, specs).decode([0., 1.])
    counts = [{'kind': 'svlbi_scan_count', 'goal_id': s['goal_id'], 'type': 'int', 'bounds': [1, 3]} for s in specs]
    candidate = DecisionCodec(ordered, [*counts, *specs]).decode([2, 1, 1., 0.])
    require_checked(literal_plan(candidate))
    assert len(candidate.goals.get_items()) == 6


def test_user_constraints_are_preserved_and_can_make_selected_order_infeasible():
    source = source_batches()
    specs = variables(source)
    source.scenario.config['constraints'].append({'name': 'user-order', 'kind': 'hard', 'owner': 'operator',
        'approval_state': 'draft', 'expression': {'kind': 'precedence',
        'before': specs[0]['goal_id'], 'after': specs[1]['goal_id'], 'min_gap_s': 0.}})
    candidate = DecisionCodec(source, specs).decode([1., 0.])
    assert any(r['name'] == 'user-order' for r in candidate.scenario.config['constraints'])
    assert literal_plan(candidate).status == 'INFEASIBLE'


def test_fixed_session_scope_translates_order_without_mutating_source_context():
    from mission_planner.domain import DynamicConstraintFeedback, TwinRunResult
    from mission_planner.domain.hierarchy import template_actions_at_placement
    from mission_planner.scenarios.spacecraft.spacecraft import demo_intent
    from mission_planner.scenarios.spacecraft.spacecraft_sessions import import_fixed_session
    from mission_planner.plugins.science.spacecraft.spacecraft_mission import MissionObservationEngine
    source = source_batches()
    source.scenario.profile.observation, source.scenario.profile.science = 'visibility', 'image'
    candidate = DecisionCodec(source, variables(source)).decode([1., 0.])
    candidate.initial_schedule = literal_plan(candidate)
    plan = GdsScheduler(TwinFixture()).plan(candidate)
    require_checked(plan)
    mission = demo_intent(exposure_s=3., scan_count=1)
    mission.scenario.profile.observation, mission.scenario.profile.science = 'single_dish', 'single_dish_completion'
    mission.scenario.horizon_s = 180.
    mission.scenario.config['fixed_svlbi_sessions'] = [
        {'session_id': 'ordered', 'mission_year': 1, 'start_s': 0., 'end_s': 160., 'locked': True},
        {'session_id': 'future', 'mission_year': 1, 'start_s': 160., 'end_s': 170., 'locked': True}]
    imported = import_fixed_session(mission, plan, session_id='ordered', name='composed')
    placement = imported.blocks[0]
    before = placement.node.contract.to_dict()
    actions = template_actions_at_placement(placement, scenario=imported.scenario)
    schedule = ScheduleCandidate(name='scope-input', scenario=imported.scenario, goals=imported.goals,
                                 actions=actions, blocks=imported.blocks)
    run = TwinRunResult(name='scope-only', schedule=schedule, success=True,
                       executed_actions=[a.clone() for a in actions], feedback=DynamicConstraintFeedback(name='literal'))
    _, view, _ = list(MissionObservationEngine()._scopes(run))[-1]
    assert not order_violations(view.schedule)
    assert placement.node.contract.to_dict() == before
    assert set(view.schedule.scenario.config['svlbi_batch_order']['session']['anchors']) == {
        placement.goal_map[key] for key in plan.scenario.config['svlbi_batch_order']['session']['anchors']}


@pytest.mark.parametrize('change', ['single', 'duplicate', 'bounds', 'optional', 'locked', 'approval'])
def test_invalid_or_protected_order_is_rejected_before_search(change):
    source = source_batches()
    specs = variables(source)
    if change == 'single': specs = specs[:1]
    elif change == 'duplicate': specs[1]['goal_id'] = specs[0]['goal_id']
    elif change == 'bounds': specs[0]['bounds'] = [-1., 1.]
    elif change == 'optional': source.goals.get(specs[0]['goal_id']).optional = True
    elif change == 'locked': source.scenario.config['locked_actions'] = [{'goal_id': specs[0]['goal_id']}]
    else: source.scenario.sandbox = False
    with pytest.raises(PlannerError, match='DECISION_INVALID|LOCKED_PLAN|CONSTRAINT_UNRELEASED'):
        DecisionCodec(source, specs)
