"""КРСДБ §2: общие времена batch, малый GDS и заданный протокольный L3."""

import pytest

from mission_planner.domain import Action, PlanEvaluation, ScheduleCandidate, TimeWindow
from mission_planner.errors import PlannerError
from mission_planner.plugins.outer.optimization.nsga import DecisionCodec
from mission_planner.plugins.scheduler.checker import check_schedule
from mission_planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
from mission_planner.scenarios.svlbi import demo_intent, demo_resources, scan_batch
from scenarios.test_svlbi_windows import TwinFixture


def intent():
    """Четыре scan дают также переход через обязательную калибровку тройки."""
    source = demo_intent(scan_count=4, service_s=1.)
    source.scenario.horizon_s = 160.
    source.scenario.config['soap_payload']['simulation']['interval'] = 160.
    source.scenario.config['resources'] = demo_resources(160.)
    for goal in source.goals.get_items():
        goal.windows = [TimeWindow(name='free', start_s=0., end_s=160.)]
    for station in source.scenario.config['stations']:
        station['availability'] = [[0., 160.]]
    return source


def variables(source):
    anchor = next(g.name for g in source.goals.get_items() if g.kind == 'science_scan')
    return [{'kind': 'svlbi_scan_duration', 'goal_id': anchor, 'bounds': [10., 300.]},
            {'kind': 'svlbi_gap_duration', 'goal_id': anchor, 'bounds': [0., 60.]}]


def test_l1_couples_all_scans_and_gap_through_gds_checker_and_repaired_vector():
    source = intent(); original = source.to_dict()
    codec = DecisionCodec(source, variables(source))
    candidate = codec.decode([12., 20.])
    assert source.to_dict() == original
    assert {g.duration_s for g in candidate.goals.get_items() if g.kind == 'science_scan'} == {12.}
    assert {g.duration_s for g in candidate.goals.get_items() if g.kind == 'calibration_scan'} == {10.}
    assert {g.duration_s for g in candidate.goals.get_items() if g.kind == 'service_scan'} == {1.}
    # Заданный допустимый warm start ограничивает поиск теста контрактом.
    # Стандартный sandbox budget 50 итераций не обещает найти любое решение.
    starts = {}
    for goal in candidate.goals.get_items():
        if goal.kind == 'science_scan':
            starts[goal.name] = 1. + 32. * goal.parameters['scan_index']
            starts[goal.parameters['service_goal_id']] = starts[goal.name] - 1.
        elif goal.kind == 'calibration_scan':
            starts[goal.name] = 78.
            starts[goal.parameters['service_goal_id']] = 77.
    candidate.initial_schedule = ScheduleCandidate(name='warm-start', scenario=candidate.scenario.clone(),
        goals=candidate.goals.clone(), actions=[Action(name=g.name, goal_id=g.name, kind=g.kind,
            target_id=g.target_id, start_s=starts[g.name], duration_s=g.duration_s,
            resources=g.resources, parameters=g.parameters) for g in candidate.goals.get_items()])
    assert check_schedule(candidate.initial_schedule).status == 'FEASIBLE'
    twin = TwinFixture()
    result = GdsScheduler(twin).plan(candidate)
    assert result.status == 'FEASIBLE', [v.to_dict() for v in result.violations]
    assert result.diagnostics['gds_grid_cells'] <= 1600
    scans = sorted((a for a in result.actions if a.kind == 'science_scan'), key=lambda a:a.parameters['scan_index'])
    assert [b.start_s-a.get_end_s() for a,b in zip(scans,scans[1:])] == [20.] * 3
    calibration = next(a for a in result.actions if a.kind == 'calibration_scan')
    assert scans[2].get_end_s() <= calibration.start_s < calibration.get_end_s() <= scans[3].start_s
    evaluation = PlanEvaluation(name='fixture', schedule=result, feasible=True)
    # Фактический phenotype берётся из расписания, а не из переданного proposal.
    assert codec.repaired([15., 25.], evaluation).tolist() == [12., 20.]
    assert {epoch for epoch, _, _ in twin.calls} == {source.scenario.epoch_utc}
    # Независимый checker видит те же gap constraints после ручной правки.
    tampered = result.clone(); target = next(a for a in tampered.actions if a.goal_id == scans[1].goal_id)
    target.start_s += 1.
    assert check_schedule(tampered).status == 'INFEASIBLE'


def test_gap_does_not_remove_service_or_calibration_to_force_a_feasible_answer():
    source = intent()
    # 1 s вмещает обычный service, но не service+calibration+service после тройки.
    candidate = DecisionCodec(source, variables(source)).decode([10., 1.])
    result = GdsScheduler(TwinFixture()).plan(candidate)
    assert result.status != 'FEASIBLE'
    assert len([g for g in candidate.goals.get_items() if g.kind == 'calibration_scan']) == 1
    assert len([g for g in candidate.goals.get_items() if g.kind == 'service_scan']) == 5


def test_decode_replaces_only_generated_gap_rules_and_keeps_user_constraints():
    source = intent(); specs = variables(source)
    candidate = DecisionCodec(source, specs).decode([11., 20.])
    existing = [c for c in candidate.scenario.config['constraints'] if not c.get('generated_svlbi_gap')]
    changed = DecisionCodec(candidate, specs).decode([13., 30.])
    gaps = [c for c in changed.scenario.config['constraints'] if c.get('generated_svlbi_gap')]
    assert len(gaps) == 3
    assert {c['expression']['min_gap_s'] for c in gaps} == {30.}
    assert {c['expression']['max_gap_s'] for c in gaps} == {30.}
    assert [c for c in changed.scenario.config['constraints'] if not c.get('generated_svlbi_gap')] == existing


def test_production_requires_explicit_released_gap_contract_before_search():
    source = intent(); source.scenario.sandbox = False
    specs = variables(source)
    with pytest.raises(PlannerError, match='CONSTRAINT_UNRELEASED'):
        DecisionCodec(source, specs)
    specs[1]['approval_state'] = 'released'
    changed = DecisionCodec(source, specs).decode([12., 20.])
    gaps = [r for r in changed.scenario.config['constraints'] if r.get('generated_svlbi_gap')]
    assert len(gaps) == 3 and all(r['approval_state'] == 'released' for r in gaps)
    assert all(r['units'] == {'min_gap_s': 's', 'max_gap_s': 's'} for r in gaps)
    # Разрешение конструкции времени не утверждает остальные физические входы.
    assert any(r['approval_state'] == 'draft' for r in changed.scenario.config['constraints'])


def test_timing_help_is_scoped_and_does_not_change_generic_instrument_variables():
    from mission_planner.domain.configuration_help import configuration_help
    rows = [r for r in configuration_help()['entries'] if r['owner'] == 'operation:optimize'
            and r['path'][:2] == ['variables', '*'] and r['scenarios'] == ['svlbi']]
    assert {'kind', 'goal_id', 'type', 'bounds', 'approval_state'} <= {r['path'][-1] for r in rows}
    assert all(r['guide'] == 'L1_optimizer/spacecraft/interferometry.md' for r in rows)


@pytest.mark.parametrize('duration,service', [(10., 1.), (300., 1.), (30.5, 1.5)])
def test_batch_constructor_preserves_inclusive_limits_and_fractional_si_times(duration, service):
    source = intent(); params = next(g.parameters for g in source.goals.get_items() if g.kind == 'science_scan')
    goals, _ = scan_batch('science', 'cal', scan_count=4, scan_duration_s=duration, service_s=service,
        calibration_duration_s=10., window_start_s=0., window_end_s=2000., bands=['GP3'],
        routine_parameters=params, calibration_parameters=params, service_parameters={'additional_power_w': 1.})
    assert [g.duration_s for g in goals.get_items() if g.kind == 'science_scan'] == [duration] * 4
    assert [g.duration_s for g in goals.get_items() if g.kind == 'service_scan'] == [service] * 5


@pytest.mark.parametrize('mutation', ['low', 'high', 'nan', 'bool', 'duplicate', 'individual', 'wrong_anchor', 'wrong_scenario', 'integer_bounds'])
def test_invalid_or_conflicting_variables_fail_before_search(mutation):
    source = intent(); specs = variables(source)
    if mutation == 'low': specs[0]['bounds'][0] = 9.
    elif mutation == 'high': specs[0]['bounds'][1] = 301.
    elif mutation == 'nan': specs[1]['bounds'][1] = float('nan')
    elif mutation == 'bool': specs[1]['bounds'][0] = False
    elif mutation == 'duplicate': specs.append(dict(specs[0]))
    elif mutation == 'individual': specs.append({'kind': 'duration', 'goal_id': specs[0]['goal_id'], 'bounds': [10., 20.]})
    elif mutation == 'wrong_anchor': specs[0]['goal_id'] = 'missing'
    elif mutation == 'integer_bounds': specs[0].update(type='int', bounds=[10.1, 30.])
    else: source.scenario.scenario = 'laboratory'
    with pytest.raises(PlannerError, match='DECISION_INVALID'):
        DecisionCodec(source, specs)


@pytest.mark.parametrize('mutation', ['locked', 'past', 'block'])
def test_protected_batch_is_not_modified(mutation):
    from mission_planner.domain import BlockPlacement, PlanNode
    source = intent(); specs = variables(source); anchor = specs[0]['goal_id']
    if mutation == 'block':
        source.blocks = [BlockPlacement(name='saved', node=PlanNode(name='frozen', level='block', mode='FROZEN'),
            start_s=0., action_map={}, goal_map={'original': anchor})]
    else:
        action = Action(name='saved', kind='science_scan', goal_id=anchor, target_id='q', start_s=0.,
            duration_s=10., locked=mutation == 'locked')
        source.initial_schedule = ScheduleCandidate(name='saved', scenario=source.scenario.clone(),
            goals=source.goals.clone(), actions=[action])
        if mutation == 'past': source.scenario.config['past_until_s'] = 1.
    with pytest.raises(PlannerError, match='LOCKED_PLAN'):
        DecisionCodec(source, specs)


@pytest.mark.parametrize('mutation', ['missing', 'duration', 'gap'])
def test_repaired_vector_requires_actual_complete_and_uniform_batch(mutation):
    source = intent(); specs = variables(source); codec = DecisionCodec(source, specs)
    candidate = codec.decode([10., 20.])
    scans = [g for g in candidate.goals.get_items() if g.kind == 'science_scan']
    actions = [Action(name=g.name, goal_id=g.name, kind=g.kind, target_id=g.target_id,
        start_s=30.*i, duration_s=10., parameters=g.parameters) for i,g in enumerate(scans)]
    if mutation == 'missing': actions.pop()
    elif mutation == 'duration': actions[1].duration_s += 1.
    else: actions[1].start_s += 1.
    evaluation = PlanEvaluation(name='literal', feasible=True, schedule=ScheduleCandidate(name='literal',
        scenario=candidate.scenario, goals=candidate.goals, actions=actions))
    with pytest.raises(PlannerError, match='REPAIRED_DECISION_MISSING'):
        codec.repaired([10., 20.], evaluation)
