"""Roll L1: геометрия и малый GDS с подменённой L3, без native rollout."""

import math
from copy import deepcopy
from types import SimpleNamespace

import numpy as np
import pytest
from scipy.spatial.transform import Rotation

from planner.domain import Action, DynamicConstraintFeedback, Goals, ScheduleCandidate
from planner.domain.plans import intent_from_schedule, require_checked
from planner.errors import PlannerError
from planner.plugins.outer.optimization.nsga import DecisionCodec
from planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
from planner.plugins.twin.spacecraft.spacecraft_instrument import pointing_reference
from tests.fixtures.spacecraft import demo_intent


def variable(*names):
    return {'kind': 'roll', 'goal_ids': list(names), 'bounds': [-math.pi, math.pi]}


def action(goal):
    return Action(name=goal.name, goal_id=goal.name, target_id=goal.target_id, kind=goal.kind,
                  start_s=2., duration_s=goal.duration_s, resources=goal.resources, parameters=deepcopy(goal.parameters))


def rotation(params):
    return Rotation.from_quat(params['target_quaternion_wxyz'], scalar_first=True)


def test_group_roll_preserves_boresight_and_repaired_genome_without_mutating_input():
    intent = demo_intent(exposure_s=2., scan_count=2)
    original = intent.to_dict()
    names = [g.name for g in intent.goals.get_items()]
    spec = variable(*names)
    codec = DecisionCodec(intent, [spec])
    candidate = codec.decode([math.pi / 2])
    axis = intent.snapshot.config['orientation']['telescope_axis_body']
    for before, after in zip(intent.goals.get_items(), candidate.goals.get_items()):
        assert np.allclose(rotation(before.parameters).apply(axis), rotation(after.parameters).apply(axis))
        assert (rotation(before.parameters).inv() * rotation(after.parameters)).magnitude() == pytest.approx(math.pi / 2)
    assert intent.to_dict() == original
    schedule = ScheduleCandidate(name='fixture', snapshot=candidate.snapshot, goals=candidate.goals,
                                 actions=[action(g) for g in candidate.goals.get_items()])
    assert codec.repaired([0.], SimpleNamespace(feasible=True, schedule=schedule)) == pytest.approx([math.pi / 2])
    # Продолжение из сохранённого intent задаёт тот же offset, не ещё один оборот.
    restored = type(candidate).from_dict(candidate.to_dict())
    repeated = DecisionCodec(restored, [spec]).decode([math.pi / 2])
    for first, second in zip(candidate.goals.get_items(), repeated.goals.get_items()):
        assert np.allclose(rotation(first.parameters).as_matrix(), rotation(second.parameters).as_matrix())
    schedule.actions[0].parameters['roll_offset_rad'] = 0.
    with pytest.raises(PlannerError, match='REPAIRED_DECISION_MISSING'):
        codec.repaired([0.], SimpleNamespace(feasible=True, schedule=schedule))


def test_roll_transforms_complete_scan_and_body_rate_with_same_sky_track():
    intent = demo_intent(exposure_s=2., scan_count=1)
    goal = intent.goals.get_items()[0]
    goal.kind, goal.duration_s = 'scan_spacecraft', 3660.
    initial = rotation(goal.parameters)
    final = initial * Rotation.from_rotvec([0., 0., .366])
    goal.parameters.update(soap={'kind': 'scan', 'velocity_rad_s': [0., 0., .0001]},
        attitude_trajectory={'offset_s': [0., 3660.], 'quaternion_wxyz': [initial.as_quat(scalar_first=True).tolist(), final.as_quat(scalar_first=True).tolist()]},
        max_angular_rate_rad_s=[.001, .001, .001])
    original = deepcopy(goal.parameters)
    candidate = DecisionCodec(intent, [variable(goal.name)]).decode([math.pi / 2])
    changed = candidate.goals.get(goal.name).parameters
    before, after = pointing_reference(original, 3660.), pointing_reference(changed, 3660.)
    axis = intent.snapshot.config['orientation']['telescope_axis_body']
    for instant in [0., 1700., 3660.]:
        assert np.allclose(before(instant).apply(axis), after(instant).apply(axis))
        assert np.allclose(before(instant).apply(original['soap']['velocity_rad_s']),
                           after(instant).apply(changed['soap']['velocity_rad_s']))
    assert changed['soap']['velocity_rad_s'] != original['soap']['velocity_rad_s']
    assert changed['max_angular_rate_rad_s'] == original['max_angular_rate_rad_s']


@pytest.mark.parametrize('protection', ['locked', 'past', 'block'])
def test_roll_rejects_protected_goals(protection):
    intent = demo_intent(exposure_s=2., scan_count=1)
    goal = intent.goals.get_items()[0]
    if protection == 'locked':
        intent.snapshot.config['locked_actions'] = [action(goal).to_dict()]
    elif protection == 'past':
        intent.initial_schedule = ScheduleCandidate(name='past', snapshot=intent.snapshot.clone(),
            goals=intent.goals.clone(), actions=[action(goal)])
        intent.snapshot.config['past_until_s'] = 3.
    else:
        from tests.fixtures.gds_inputs import fixture
        intent = fixture()
        intent.snapshot.domain = 'spacecraft'
        goal = intent.goals.get('B:scan-0')
    with pytest.raises(PlannerError, match='LOCKED_PLAN'):
        DecisionCodec(intent, [variable(goal.name)]).decode([.4])


def test_roll_rejects_ambiguous_and_unmodeled_inputs():
    intent = demo_intent(exposure_s=2., scan_count=1)
    goal = intent.goals.get_items()[0]
    with pytest.raises(PlannerError, match='ROLL_TARGET_OVERLAP'):
        DecisionCodec(intent, [variable(goal.name), variable(goal.name)])
    with pytest.raises(PlannerError, match='DECISION_GOAL_INVALID'):
        DecisionCodec(intent, [variable('unknown')])
    for bad in (float('nan'), float('inf')):
        with pytest.raises(PlannerError):
            DecisionCodec(intent, [variable(goal.name)]).decode([bad])
    goal.kind = 'unmodeled_instrument'
    with pytest.raises(PlannerError, match='ROLL_MODE_UNSUPPORTED'):
        DecisionCodec(intent, [variable(goal.name)]).decode([.1])
    intent.snapshot.domain = 'antennaarray'
    with pytest.raises(PlannerError, match='ROLL_DOMAIN_INVALID'):
        DecisionCodec(intent, [variable(goal.name)]).decode([.1])


def test_single_dish_calibration_roll_survives_reselection_and_frozen_id_mapping():
    from tests.planner.spacecraft.test_calibration_planning import program
    from tests.planner.spacecraft.test_calibration_planning import TwinFixture
    from planner.domain import BlockContract
    from planner.domain.hierarchy import configuration_hash
    from planner.domain.plans import freeze_selection, insert_block
    from planner.plugins.scheduler.spacecraft.calibrations.options import calibration_violations
    scheduler = GdsScheduler(TwinFixture())
    source = program()
    # Тестовый oracle подтверждает двухсекундный переход. Исходные 10 s
    # честно не помещаются в 2–5 s разрыв этой синтетической пары.
    source.snapshot.config['transition']['duration_grid_s'] = [2.]
    planned = scheduler.plan(source)
    require_checked(planned)
    intent = intent_from_schedule(planned, name='roll')
    cal = next(g for g in intent.goals.get_items() if g.kind == 'calibration')
    candidate = DecisionCodec(intent, [variable(cal.name)]).decode([.7])
    repaired = scheduler.plan(candidate)
    require_checked(repaired)
    assert next(a for a in repaired.actions if a.kind == 'calibration').parameters['roll_offset_rad'] == .7
    assert not calibration_violations(repaired)
    block = freeze_selection(repaired, [a.name for a in repaired.actions], name='pair',
        contract=BlockContract(name='contract', validated_config_hashes=[configuration_hash(repaired.snapshot)]))
    target = ScheduleCandidate(name='new', snapshot=repaired.snapshot.clone(), goals=Goals(name='empty'))
    inserted = insert_block(target, block, 2., {}, name='mapped', placement_id='copy')
    result = scheduler.repair(inserted, DynamicConstraintFeedback(name='check'))
    require_checked(result)
    assert not calibration_violations(result)
    assert result.goals.get('copy:point-0').parameters['calibration_roll_offset_rad'] == .7


def test_new_roll_cannot_reuse_zero_slew_when_transition_no_longer_fits():
    from tests.planner.spacecraft.test_calibration_planning import program
    from tests.planner.spacecraft.test_calibration_planning import TwinFixture
    scheduler = GdsScheduler(TwinFixture())
    intent = intent_from_schedule(scheduler.plan(program()), name='roll')
    cal = next(g for g in intent.goals.get_items() if g.kind == 'calibration')
    candidate = DecisionCodec(intent, [variable(cal.name)]).decode([.7])
    result = scheduler.plan(candidate)
    assert result.status == 'INFEASIBLE'
    assert result.diagnostics['calibration_selection']['attempts'][0]['slew_s'] == 10.


def test_svlbi_roll_rebuilds_calibration_and_service_together():
    from tests.planner.interferometry.test_svlbi_calibration import planned
    from tests.planner.interferometry.test_svlbi_calibration import TwinFixture
    from planner.plugins.scheduler.spacecraft.calibrations.interferometry import calibration_options
    intent = intent_from_schedule(planned(), name='roll')
    cal = next(g for g in intent.goals.get_items() if g.kind == 'calibration_scan')
    candidate = DecisionCodec(intent, [variable(cal.name)]).decode([.6])
    revised = candidate.goals.get(cal.name)
    service = candidate.goals.get(revised.parameters['service_goal_id'])
    assert revised.parameters['roll_offset_rad'] == service.parameters['roll_offset_rad'] == .6
    assert revised.parameters['target_quaternion_wxyz'] == service.parameters['target_quaternion_wxyz']
    options, _ = calibration_options(candidate.snapshot, candidate.goals, revised)
    assert all(o['goal'].parameters['roll_offset_rad'] == o['service'].parameters['roll_offset_rad'] == .6 for o in options)
    result = GdsScheduler(TwinFixture()).plan(candidate)
    require_checked(result)
    assert next(a for a in result.actions if a.kind == 'calibration_scan').parameters['roll_offset_rad'] == .6
    with pytest.raises(PlannerError, match='ROLL_SERVICE_INVALID'):
        DecisionCodec(intent, [variable(service.name)]).decode([.1])


def test_unknown_instrument_supplies_decision_handler_without_core_changes():
    intent = demo_intent(exposure_s=2., scan_count=1)
    intent.snapshot.domain = 'laboratory'
    calls = []
    class Voltage:
        def validate(self, intent, variables):
            calls.append('validate')
        def finalize(self, candidate, variables):
            calls.append('finalize')
        def apply(self, candidate, spec, value):
            candidate.decisions['voltage'] = value
        def repaired(self, spec, evaluation, requested):
            return evaluation.schedule.repaired_decisions['voltage']
    instrument = Voltage()
    codec = DecisionCodec(intent, [{'kind': 'voltage', 'bounds': [1., 2.]}],
                          handlers={'voltage': instrument, 'bias': instrument})
    candidate = codec.decode([1.5])
    assert calls == ['validate', 'finalize']
    assert candidate.decisions['voltage'] == 1.5 and 'voltage' not in intent.decisions
    assert codec.repaired([1.5], SimpleNamespace(feasible=True,
        schedule=SimpleNamespace(actions=[], repaired_decisions={'voltage': 1.7}))) == pytest.approx([1.7])


def test_outer_roll_search_and_resume_use_rebuilt_l2_plans(tmp_path):
    """Четыре L1 предложения, малый GDS, двухсекундный протокольный oracle.

    Цель тестового evaluator — сумма подтверждённых им длительностей slew;
    это проверка передачи метрик/checkpoint, не поиск физического оптимума.
    """
    from tests.planner.spacecraft.test_calibration_planning import program
    from tests.planner.spacecraft.test_calibration_planning import TwinFixture
    from planner.domain import PlanEvaluation
    from planner.plugins.outer.optimization.nsga import OuterOptimizer
    from planner.plugins.outer.spacecraft.spacecraft_decisions import SpacecraftRoll
    source = program()
    source.snapshot.config['transition']['duration_grid_s'] = [2.]
    source.snapshot.config['objectives'] = [{'name': 'slew', 'source': 'planning',
        'metric': 'fixture_slew_s', 'unit': 's', 'direction': 'min'}]
    scheduler = GdsScheduler(TwinFixture())
    intent = intent_from_schedule(scheduler.plan(source), name='roll')
    cal = next(g for g in intent.goals.get_items() if g.kind == 'calibration')
    calls = []
    def evaluate(candidate):
        result = scheduler.plan(candidate)
        require_checked(result)
        offset = next(a.parameters['roll_offset_rad'] for a in result.actions if a.kind == 'calibration')
        calls.append(offset)
        return PlanEvaluation(name='fixture', schedule=result, feasible=True,
            objectives={'slew': sum(a.duration_s for a in result.actions if a.kind == 'slew')}, objective_units={'slew': 's'})
    import inspect
    class OriginalRoll(SpacecraftRoll):
        IMPLEMENTATION_FILES = {'parent': inspect.getfile(SpacecraftRoll)}
    engine = OuterOptimizer(version_provider=lambda: {'fixture': True}, decision_handlers={'roll': OriginalRoll()})
    first = engine.optimize(intent, [variable(cal.name)], evaluate, tmp_path, generations=1, population=4)
    assert first['front'] and len(calls) == 4 and len(set(calls)) == 4
    def forbidden(candidate):
        pytest.fail('Checkpoint must not repeat GDS/L3')
    assert engine.optimize(intent, [variable(cal.name)], forbidden, tmp_path, generations=1, population=4) == first
    class NewRoll(OriginalRoll):
        """Даже другой обработчик в том же файле должен менять identity."""
    changed = OuterOptimizer(version_provider=lambda: {'fixture': True}, decision_handlers={'roll': NewRoll()})
    with pytest.raises(PlannerError, match='CHECKPOINT_MISMATCH'):
        changed.optimize(intent, [variable(cal.name)], forbidden, tmp_path, generations=1, population=4)
