"""Правила порядка на 2–4 синтетических сканах; без геометрии сети/ПВЗ."""

from copy import deepcopy

import gds
import pytest

from mission_planner.domain import Action, ConstraintSpec, DynamicConstraintFeedback, EngineProfile, ExperimentIntent, Goals, ObservationGoal, ScenarioSnapshot, ScheduleCandidate, TimeWindow
from mission_planner.plugins.scheduler.antenna.antenna_visit_rules import compile_visit_rules
from mission_planner.plugins.scheduler.antenna.antenna_visit_rules import sequence_issues
from mission_planner.plugins.scheduler.antenna.antenna_visit_rules import ScanVisit
from mission_planner.errors import PlannerError
from mission_planner.plugins.scheduler.checker import check_schedule
from mission_planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler


def rule(**expression):
    return ConstraintSpec(name='visits', kind='hard', expression={'kind': 'antenna_visit', 'source_ids': ['A'], **expression},
        units={'min_revisit_s': 's', 'max_revisit_s': 's', 'max_consecutive': '1'}).to_dict()


def fixture(constraint=None, *, starts=(0., 2., 4.), targets=('A', 'A', 'B'), horizon=8.):
    scenario = ScenarioSnapshot(frame="ICRF", name='visits-fixture', scenario='antennaarray', epoch_utc='2026-10-10T00:00:00Z',
        horizon_s=horizon, time_quantum_s=1., profile=EngineProfile(twin="antenna", observation="eop", science="fisher", name='fixture'), config={
            'sources': [{'source_id': key, 'frame': 'ICRF', 'ra_rad': ra, 'dec_rad': 0.} for key, ra in [('A', 0.), ('B', 3.)]],
            'stations': [{'station_id': key, 'initial_state': {'az_deg': 0., 'el_deg': 0.}} for key in ('a', 'b', 'c')],
            'scan_duration_range_s': [1., 2.], 'minimum_stations_per_science_scan': 3,
            'gds': {'iterations': 30, 'restarts': 1, 'repair_steps': 40}, 'constraints': [constraint] if constraint else []})
    goals, actions = Goals(name='goals'), []
    for i, (start, target) in enumerate(zip(starts, targets, strict=True)):
        name = 'scan-'+str(i)
        goals.add(ObservationGoal(name=name, kind='science_scan', target_id=target, duration_s=1., resources=['a', 'b', 'c']))
        actions.append(Action(name=name, goal_id=name, kind='science_scan', target_id=target, start_s=start, duration_s=1., resources=['a', 'b', 'c']))
    return ScheduleCandidate(name='visits', scenario=scenario, goals=goals, actions=actions)


def issues(constraint, *, times=(0., 2., 4.), targets=('A', 'A', 'A'), horizon=8.):
    plan = fixture(constraint, starts=times, targets=targets, horizon=horizon)
    rules = compile_visit_rules(plan.scenario)
    visits = [ScanVisit(a.name, a.target_id, a.start_s) for a in plan.actions]
    return list(sequence_issues(rules, visits, horizon))


def test_maximum_checks_consecutive_visits_not_all_pairs():
    assert issues(rule(max_revisit_s=3.)) == []  # first-to-last=4 is NOT a violation.
    failed = issues(rule(max_revisit_s=1.))
    assert [i['activity_ids'] for i in failed] == [['scan-0', 'scan-1'], ['scan-1', 'scan-2']]
    assert all(i['observed']['value'] == 2. and i['limit']['unit'] == 's' for i in failed)


def test_edges_are_explicit_and_do_not_impose_minimum_on_session_boundaries():
    assert issues(rule(min_revisit_s=2., max_revisit_s=4., include_horizon_edges=True)) == []
    assert {i['code'] for i in issues(rule(max_revisit_s=3., include_horizon_edges=True))} == {'ANTENNA_REVISIT_MAX'}
    assert issues(rule(max_revisit_s=3.), times=(), targets=()) == []
    empty = issues(rule(max_revisit_s=3., include_horizon_edges=True), times=(), targets=())
    assert len(empty) == 1 and empty[0]['time_range'] == [0., 8.]


def test_sectors_overlap_independently_and_only_other_direction_breaks_run():
    violation = issues(rule(max_consecutive=1), targets=('A', 'A', 'B'))
    assert len(violation) == 1 and violation[0]['observed'] == {'value': 2, 'unit': '1'}
    assert issues(rule(max_consecutive=1), targets=('A', 'B', 'A')) == []
    both = issues(rule(source_ids=['A', 'B'], max_consecutive=2), targets=('A', 'B', 'A'))
    assert both[0]['activity_ids'] == ['scan-0', 'scan-1', 'scan-2']


def test_units_and_subsecond_boundaries_are_not_rounded_to_a_time_grid():
    value = rule(min_revisit_s=.2, max_revisit_s=.2)
    assert issues(value, times=(.1, .3, .5)) == []
    assert issues(value, times=(.1, .30001, .5))
    converted = rule(max_revisit_s=.05)
    converted['units']['max_revisit_s'] = 'min'
    assert issues(converted) == []


@pytest.mark.parametrize('expression', [
    {'min_revisit_s': -1}, {'max_revisit_s': 0}, {'max_revisit_s': True}, {'max_revisit_s': float('nan')},
    {'min_revisit_s': 3, 'max_revisit_s': 2}, {'max_consecutive': 0}, {'max_consecutive': 2.5},
    {'max_consecutive': True}, {'max_consecutive': 1, 'include_horizon_edges': True},
    {'max_revisit_s': 2, 'include_horizon_edges': 'true'}, {'max_revisit_s': 2, 'extra': 1},
    {'source_ids': [], 'max_revisit_s': 2}, {'source_ids': ['missing'], 'max_revisit_s': 2},
])
def test_invalid_policy_rejected_before_solver(expression):
    with pytest.raises(PlannerError):
        compile_visit_rules(fixture(rule(**expression)).scenario)


def test_unreleased_soft_wrong_scenario_and_missing_units_fail_explicitly():
    for field, value in [('kind', 'soft'), ('units', {}), ('units', {'max_revisit_s': 'deg'})]:
        configured = rule(max_revisit_s=2.)
        configured[field] = value
        with pytest.raises(PlannerError): compile_visit_rules(fixture(configured).scenario)
    plan = fixture(rule(max_revisit_s=2.))
    plan.scenario.sandbox = False
    with pytest.raises(PlannerError, match='CONSTRAINT_UNRELEASED'): compile_visit_rules(plan.scenario)
    plan.scenario.scenario = 'spacecraft'
    with pytest.raises(PlannerError, match='CONSTRAINT_SCENARIO_MISMATCH'): compile_visit_rules(plan.scenario)


def test_sparse_healpix_sector_uses_same_icrf_cells_as_quality_maps():
    from astropy import units as u
    from astropy_healpix import HEALPix
    nside = 2**25
    pixel = int(HEALPix(nside=nside, order='nested').lonlat_to_healpix(0*u.rad, 0*u.rad))
    configured = rule(max_consecutive=1)
    del configured['expression']['source_ids']
    configured['expression']['sky_pixels'] = {'nside': nside, 'pixel_ids': [pixel]}
    rules = compile_visit_rules(fixture(configured).scenario)
    assert rules[0].members == frozenset({'A'})
    assert compile_visit_rules(fixture(configured).scenario, selected_source_ids={'B'})[0].members == frozenset()


def test_manual_check_and_native_repair_use_the_same_rule_without_fixed_order():
    plan = fixture(rule(min_revisit_s=3., max_consecutive=1))
    before = deepcopy(plan.to_dict())
    checked = check_schedule(plan)
    assert {v.code for v in checked.violations} == {'ANTENNA_REVISIT_MIN', 'ANTENNA_SECTOR_CONSECUTIVE'}
    repaired = GdsScheduler(physical_checks=False).repair(plan, DynamicConstraintFeedback(name='feedback'))
    assert repaired.status == 'FEASIBLE', repaired.to_dict()
    assert check_schedule(repaired).status == 'FEASIBLE'
    order = [a.target_id for a in sorted(repaired.actions, key=lambda a: a.start_s)]
    assert order == ['A', 'B', 'A']
    assert repaired.diagnostics['gds_counters']['schedule_validator_calls'] > 0
    assert plan.to_dict() == before


def test_local_repair_checks_fixed_suffix_and_prefix_together():
    plan = fixture(rule(max_revisit_s=4.), starts=(0., 2., 8.), targets=('A', 'A', 'A'), horizon=10.)
    plan.goals.get('scan-1').windows = [TimeWindow(name='move', start_s=2., end_s=7.)]
    original = [plan.actions[i].to_dict() for i in (0, 2)]
    repaired = GdsScheduler(physical_checks=False).repair(plan, DynamicConstraintFeedback(name='feedback'),
        window_s=[2., 7.], goal_ids=['scan-1'])
    assert repaired.status == 'FEASIBLE', repaired.to_dict()
    assert next(a.start_s for a in repaired.actions if a.goal_id == 'scan-1') == 4.
    assert [a.to_dict() for a in repaired.actions if a.goal_id != 'scan-1'] == original
    assert repaired.diagnostics['gds_grid_cells'] == 5


def test_optional_visit_can_be_inserted_to_fill_maximum_gap():
    plan = fixture(rule(max_revisit_s=4.), starts=(0., 4., 8.), targets=('A', 'A', 'A'), horizon=10.)
    for i in (0, 2):
        plan.actions[i].locked = True
    plan.scenario.config['locked_actions'] = [a.to_dict() for a in plan.actions if a.locked]
    plan.goals.get('scan-1').optional = True
    plan.actions = [a for a in plan.actions if a.goal_id != 'scan-1']
    repaired = GdsScheduler(physical_checks=False).repair(plan, DynamicConstraintFeedback(name='feedback'))
    assert repaired.status == 'FEASIBLE', repaired.to_dict()
    assert {a.goal_id for a in repaired.actions} == {'scan-0', 'scan-1', 'scan-2'}


def test_native_callback_is_rechecked_and_validates_its_contract():
    problem = gds.Problem(3, 1.)
    resource = gds.Resource(); resource.name = 'fixture'
    problem.add_resource(resource)
    action = gds.Action(); action.name = 'a'
    mode = gds.Mode(); mode.resource = 0; mode.duration = 1.
    action.modes = [mode]; problem.add_action(action)
    calls = []
    def validate(placements):
        calls.append(placements[0].start)
        violation = gds.Violation(); violation.kind = 'late'; violation.message = 'Слишком рано'; violation.actions = [0]
        return [violation] if placements[0].start < 2 else []
    problem.set_schedule_validator(validate, 'test-1')
    compiled = problem.compile()
    first = next(i for i,p in enumerate(compiled.domains[0]) if p.start == 0)
    assert not compiled.evaluate([first]).feasible
    assert not compiled.evaluate([first]).feasible
    assert calls == [0, 0]  # duration cache не подавляет глобальный callback.
    options = gds.SolverOptions(); options.repair_steps = 10
    result = gds.min_conflicts(compiled, [first], options)
    assert result.feasible and result.placements[0].start == 2
    with pytest.raises(ValueError): problem.set_schedule_validator(validate, '')
    def invalid(placements):
        v = gds.Violation(); v.kind='bad'; v.message='bad'; v.actions=[99]
        return [v]
    problem.set_schedule_validator(invalid, 'bad-1')
    with pytest.raises(ValueError, match='участник'): problem.compile().evaluate([first])


def test_event_history_participates_in_future_visit_rules(monkeypatch):
    from antenna.test_antenna_state import checked_plan
    from antenna.test_antenna_events import outage
    from mission_planner.plugins.scheduler.antenna.antenna_events import prepare_antenna_event
    from mission_planner.plugins.scheduler.antenna.antenna_visit_rules import schedule_visit_violations
    parent = checked_plan(monkeypatch)
    draft, _ = prepare_antenna_event(parent, outage(at=15, end=18))
    configured = rule(source_ids=['fixed'], min_revisit_s=8.)
    draft.scenario.config['constraints'] = [configured]
    future = parent.actions[0].clone()
    future.name = future.goal_id = 'future'
    future.start_s = 16.
    draft.actions = [future]
    violations = schedule_visit_violations(draft)
    assert len(violations) == 1 and violations[0].code == 'ANTENNA_REVISIT_MIN'
    assert violations[0].time_range == [10., 16.]
    assert violations[0].activity_ids == ['scan', 'future']


def test_l3_accepts_only_schedule_passing_visit_policy(monkeypatch):
    from antenna.test_antenna_state import checked_plan
    from mission_planner.plugins.twin.antenna.antennaarray import AntennaTwin
    parent = checked_plan(monkeypatch)
    parent.scenario.config['constraints'] = [rule(source_ids=['fixed'], max_revisit_s=10., include_horizon_edges=True)]
    confirmed = check_schedule(parent, dynamics=True)
    assert confirmed.status == 'FEASIBLE'
    assert AntennaTwin().simulate_nominal(confirmed).success
    parent.scenario.config['constraints'][0]['expression']['max_revisit_s'] = 9.
    invalid = check_schedule(parent, dynamics=True)
    assert invalid.status == 'INFEASIBLE'
    with pytest.raises(PlannerError): AntennaTwin().simulate_nominal(invalid)
