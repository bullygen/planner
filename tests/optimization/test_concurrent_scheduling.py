"""8 секунд/три действия: общий resource contract и причинность L2, без SOAP."""

from copy import deepcopy

import pytest

from mission_planner.domain import (Action, DynamicConstraintFeedback, EngineProfile, ExperimentIntent,
    Goals, ObservationGoal, ScenarioSnapshot, ScheduleCandidate, TimeWindow, TwinRunResult, Violation)
from mission_planner.domain.concurrent_resources import ConcurrentResources
from mission_planner.errors import PlannerError
from mission_planner.plugins.scheduler.checker import check_schedule
from mission_planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler


def example():
    config = {'sources': [], 'constraints': [],
        'soap_payload': {'spacecraft': {'quaternion': [1., 0., 0., 0.], 'angular_velocity': [0., 0., 0.]}},
        'transition': {'duration_grid_s': [1.], 'max_native_evaluations': 50,
                       'angular_rate_tolerance_rad_s': .001, 'routine_parameters': {}},
        'gds': {'iterations': 20, 'restarts': 1, 'repair_steps': 20},
        'concurrent_actions': {'compatible_pairs': [['dwell', 'downlink']],
            'resource_limits': {'bus': {'capacity': 10., 'unit': 'bit/s'},
                                'radio-1': {'capacity': 1., 'unit': '1', 'availability_s': [[0., 8.]]}}}}
    goals = Goals(name='goals')
    for i, start in enumerate((0., 4.)):
        goals.add(ObservationGoal(name=f'dwell-{i}', kind='dwell', target_id='', duration_s=2.,
            resources=['spacecraft', 'bus'], parameters={'soap': {'kind': 'stop'}, 'resource_demands': {'bus': 4.}},
            windows=[TimeWindow(name='fixed', start_s=start, end_s=start+2.)]))
    goals.add(ObservationGoal(name='link', kind='downlink', target_id='', duration_s=4.,
        resources=['radio-1', 'bus'], parameters={'soap': {'kind': 'none'}, 'resource_demands': {'bus': 6.}},
        windows=[TimeWindow(name='available', start_s=0., end_s=8.)]))
    return ExperimentIntent(name='parallel', goals=goals, scenario=ScenarioSnapshot(name='fixture', scenario='spacecraft',
        epoch_utc='2026-01-01T00:00:00Z', horizon_s=8., time_quantum_s=1., config=config,
        profile=EngineProfile(name='fixture', twin='soap')))


def placement(compiled, link_start):
    return [next(i for i, p in enumerate(domain) if p.start == start)
            for domain, start in zip(compiled.domains, (0, 4, link_start), strict=True)]


class CoupledFixture:
    """Контрактный oracle: запрещает связь во время первого dwell, без модели физики."""
    def __init__(self):
        self.calls = []

    def simulate_nominal(self, schedule, seed):
        self.calls.append(schedule.clone())
        failed = any(a.kind == 'downlink' and a.start_s < 2. for a in schedule.actions)
        return TwinRunResult(name='oracle', schedule=schedule, success=not failed,
            final_state={'quaternion_wxyz': [1., 0., 0., 0.], 'angular_velocity_body_rad_s': [0., 0., 0.]},
            feedback=DynamicConstraintFeedback(name='oracle', violations=[Violation(
                name='coupling', code='FIXTURE_COUPLING', message='Контрактная подстановка')] if failed else []))


def test_parallel_context_rechecks_neighbor_and_preserves_partial_action_contract():
    source, model = example(), CoupledFixture()
    original = source.to_dict()
    report = {}
    problem, _ = GdsScheduler(spacecraft_twin=model).compile(source, _callback_report=report)
    compiled = problem.compile()
    assert not model.calls
    assert not compiled.evaluate(placement(compiled, 0)).feasible
    # Тот же state линии корпуса, но новый сосед: старый отказ не кэшируется.
    assert compiled.evaluate(placement(compiled, 2)).feasible
    assert any(call.scenario.horizon_s == 2. and any(a.kind == 'downlink' and a.duration_s == 4.
               and a.get_end_s() > 2. for a in call.actions) for call in model.calls)
    assert model.calls[-1].scenario.horizon_s == 8.
    assert {a.goal_id for a in model.calls[-1].actions} == {'dwell-0', 'dwell-1', 'link'}
    count = len(model.calls)
    assert not compiled.evaluate(placement(compiled, 0)).feasible
    assert compiled.evaluate(placement(compiled, 2)).feasible
    assert len(model.calls) == count
    assert source.to_dict() == original
    prefix = next(call for call in model.calls if any(a.get_end_s() > call.scenario.horizon_s for a in call.actions))
    assert 'HORIZON' in {v.code for v in check_schedule(prefix).violations}  # Исключение только внутреннего prefix.


def test_solver_and_local_repair_keep_actual_parallel_actions():
    source, model = example(), CoupledFixture()
    solver = GdsScheduler(spacecraft_twin=model)
    result = solver.plan(source)
    assert result.status == 'FEASIBLE', result.to_dict()
    link = next(a for a in result.actions if a.kind == 'downlink')
    assert link.start_s >= 2. and link.start_s < 6.
    assert any(a.kind == 'dwell' and a.start_s < link.get_end_s() and a.get_end_s() > link.start_s for a in result.actions)
    model.calls.clear()
    repaired = solver.repair(result, DynamicConstraintFeedback(name='feedback'), window_s=[2., 8.], goal_ids=['link'])
    assert repaired.status == 'FEASIBLE', repaired.to_dict()
    assert next(a for a in repaired.actions if a.goal_id == 'dwell-0').to_dict() == next(a for a in result.actions if a.goal_id == 'dwell-0').to_dict()
    assert all(any(a.goal_id == 'dwell-0' for a in call.actions) for call in model.calls)


def test_auxiliary_only_still_checks_whole_horizon():
    source, model = example(), CoupledFixture()
    goal = source.goals.get('link').clone()
    goal.windows = [TimeWindow(name='fixed', start_s=4., end_s=8.)]
    source.goals = Goals(name='only-link', items={goal.name: goal})
    result = GdsScheduler(spacecraft_twin=model).plan(source)
    assert result.status == 'FEASIBLE', result.to_dict()
    assert model.calls and all(c.scenario.horizon_s == 8. for c in model.calls)


def test_auxiliary_preserves_body_command_sequence():
    from mission_planner.plugins.twin.spacecraft.soap_twin import action_sequence
    source = example()
    actions = [Action(name=g.name, goal_id=g.name, kind=g.kind, target_id=g.target_id,
        start_s=start, duration_s=g.duration_s, resources=g.resources, parameters=g.parameters)
        for g, start in zip(source.goals.get_items(), (0., 4., 0.), strict=True)]
    plan = ScheduleCandidate(name='sequence', scenario=source.scenario, goals=source.goals, actions=actions)
    assert action_sequence(plan) == action_sequence(ScheduleCandidate(name='body', scenario=source.scenario,
        goals=source.goals, actions=actions[:2]))


def test_serial_mode_does_not_allocate_redundant_native_resource_traces():
    source = example()
    del source.scenario.config['concurrent_actions']
    source.goals = Goals(name='serial', items={g.name: g for g in source.goals.get_items() if g.kind == 'dwell'})
    for goal in source.goals.get_items():
        goal.resources = ['spacecraft', 'detector-a', 'detector-b']
        goal.parameters['resource_demands'] = {}
    problem = GdsScheduler(physical_checks=False).compile(source)[0]
    assert len(problem.resources) == 1  # Память native trace не умножается на число приборов.
    compiled = problem.compile()
    assert compiled.evaluate([0, 0]).feasible


def test_matrix_capacity_availability_and_manual_changes_agree_with_native_gds():
    source = example()
    source.scenario.config['concurrent_actions']['resource_limits']['radio-1']['availability_s'] = [[2., 4.], [4., 8.]]
    solver = GdsScheduler(physical_checks=False)
    problem, _ = solver.compile(source)
    compiled = problem.compile()
    assert [p.start for p in compiled.domains[2]] == [2, 3, 4]
    assert compiled.evaluate(placement(compiled, 2)).feasible
    result = solver.plan(source)
    assert result.status == 'FEASIBLE'
    broken = result.clone()
    next(a for a in broken.actions if a.kind == 'downlink').parameters['resource_demands']['bus'] = 1.
    assert 'RESOURCE_MISMATCH' in {v.code for v in check_schedule(broken).violations}
    for field, value, code in [('capacity', 9., 'RESOURCE_CAPACITY'), ('matrix', [], 'ACTION_INCOMPATIBLE')]:
        variant = source.clone()
        policy = variant.scenario.config['concurrent_actions']
        if field == 'capacity':
            policy['resource_limits']['bus']['capacity'] = value
        else:
            policy['compatible_pairs'] = value
        compiled = solver.compile(variant)[0].compile()
        assert not compiled.evaluate(placement(compiled, 2)).feasible
        result.scenario.config = deepcopy(variant.scenario.config)
        assert code in {v.code for v in check_schedule(result).violations}


def test_generic_capacity_counts_three_consumers_and_half_open_boundaries():
    policy = ConcurrentResources({'concurrent_actions': {'compatible_pairs': [['laboratory-task', 'laboratory-task']],
        'resource_limits': {'flow': {'capacity': 10., 'unit': 'm3/s'}}}})
    actions = [Action(name=str(i), goal_id=str(i), kind='laboratory-task', target_id='', start_s=0., duration_s=2.,
        resources=['flow'], parameters={'resource_demands': {'flow': 4.}}) for i in range(3)]
    errors = policy.violations(actions)
    assert len(errors) == 1 and errors[0].code == 'RESOURCE_CAPACITY'
    assert errors[0].observed == {'load': 12., 'unit': 'm3/s'} and set(errors[0].activity_ids) == {'0', '1', '2'}
    actions[-1].start_s = 2.
    assert not policy.violations(actions)


@pytest.mark.parametrize('change', [
    {'resource_limits': {'bus': {'capacity': float('nan'), 'unit': 'bit/s'}}},
    {'resource_limits': {'bus': {'capacity': 10.}}}, {'compatible_pairs': [['only-one']]},
    {'resource_limits': {'radio': {'capacity': 1., 'unit': '1', 'availability_s': [[2., 1.]]}}},
])
def test_policy_rejects_ambiguous_inputs(change):
    with pytest.raises(PlannerError, match='CONCURRENT_RESOURCE_INVALID'):
        ConcurrentResources({'concurrent_actions': change})


def test_auxiliary_requires_explicit_matrix_and_cannot_command_body():
    source = example()
    del source.scenario.config['concurrent_actions']
    with pytest.raises(PlannerError, match='COMPATIBILITY_MATRIX_REQUIRED'):
        GdsScheduler().compile(source)
    source = example()
    source.goals.get('link').parameters['requires_pointing'] = True
    with pytest.raises(PlannerError, match='AUXILIARY_CONTROL_INVALID'):
        GdsScheduler().compile(source)


def test_separate_brtks_share_bus_and_duplicate_stream_requires_synchronous_start():
    source = example()
    policy = source.scenario.config['concurrent_actions']
    policy['resource_limits']['bus']['capacity'] = 20.
    policy['compatible_pairs'].append(['downlink', 'downlink'])
    first = source.goals.get('link')
    first.parameters.update(data_mode='duplicate', data_stream_id='packet-set', channel_rates_bps=[8.], group_fractions=[1.])
    second = first.clone()
    second.name, second.resources = 'link-2', ['radio-2', 'bus']
    source.goals.add(second)
    compiled = GdsScheduler(physical_checks=False).compile(source)[0].compile()
    def assignments(starts):
        return [next(i for i, p in enumerate(domain) if p.start == start)
                for domain, start in zip(compiled.domains, starts, strict=True)]
    assert compiled.evaluate(assignments((0, 4, 2, 2))).feasible
    assert not compiled.evaluate(assignments((0, 4, 2, 3))).feasible
    source.goals.get('link-2').resources = ['radio-1', 'bus']
    compiled = GdsScheduler(physical_checks=False).compile(source)[0].compile()
    assert not compiled.evaluate(assignments((0, 4, 2, 2))).feasible


def test_session_constructor_declares_two_radios_and_science_bus_without_execution(monkeypatch):
    """Только несколько десятков записей конфигурации; орбита и solver не запускаются."""
    from mission_planner.scenarios import svlbi_session
    monkeypatch.setattr(svlbi_session, 'with_orbit_file', lambda payload, orbit: payload)
    source = svlbi_session.multiday_demo_intent({'epoch_utc': '2026-01-01T00:00:00Z',
        'target': {'source_id': 'fixture', 'ra_rad': 0., 'dec_rad': 0.}, 'prepared_orbit': {}},
        shared_bus_capacity_bps=1e12)
    policy = ConcurrentResources(source.scenario.config)
    goals = source.goals.get_items()
    links = [g for g in goals if g.kind.startswith('downlink')]
    assert len(links) == 6 and {g.kind for g in links} == {'downlink_a', 'downlink_b'}
    for goal in links:
        assert goal.parameters['soap']['kind'] == 'none' and 'spacecraft' not in goal.resources
        assert goal.parameters['channel_rates_bps'] == [600e6]
        assert policy.demands(goal)['shared_bus'] == 600e6
    for goal in goals:
        if goal.parameters.get('recording_streams'):
            assert policy.demands(goal)['shared_bus'] > 0
            assert goal.parameters['recording_bus_resource'] == 'shared_bus'
    assert len([g for g in goals if g.name.startswith('downlink-hold')]) == 3
