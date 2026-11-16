"""Проектные 3600 s: три–семь отсчётов, десятки слотов GDS, без SOAP rollout."""

from copy import deepcopy

import pytest

from mission_planner.app.registry import engine_spec
from mission_planner.domain import Action, DynamicConstraintFeedback, ObservationGoal, TwinRunResult
from mission_planner.domain.plans import require_checked
from mission_planner.errors import PlannerError
from mission_planner.plugins.scheduler.checker import check_schedule
from mission_planner.plugins.twin.spacecraft.spacecraft_dump_feedback import dump_feedback
from mission_planner.plugins.twin.spacecraft.spacecraft_failures import apply_failures
from mission_planner.plugins.twin.spacecraft.spacecraft_failures import compile_failures
from mission_planner.plugins.twin.spacecraft.spacecraft_failures import validate_named_failures
from mission_planner.plugins.twin.recovery import repair_case
from spacecraft.test_dump_stabilization import plan
from spacecraft.test_dump_stabilization import telemetry
from application.test_recovery import craft_registry


def fault():
    return {'type': 'dump_long_stabilization', 'dump_goal_ids': ['recovery:dump'], 'policy': {'offset_s': 3600., 'slope_s_per_mm_s': 0.}}


def test_named_pessimistic_rule_preserves_commands_and_measured_impulse():
    parent = plan(duration=84.)
    before = parent.to_dict()
    variant = parent.clone(); apply_failures(variant, [fault()])
    assert [a.to_dict() for a in variant.actions] == [a.to_dict() for a in parent.actions]
    assert variant.goals.to_dict() == parent.goals.to_dict()
    assert check_schedule(variant).status == 'FEASIBLE'
    errors, durations, measured = dump_feedback(variant, telemetry(variant))
    assert durations == {'recovery:stabilize': 3600.}
    assert [v.code for v in errors] == ['STABILIZATION_TOO_SHORT']
    assert measured[0]['policy'] == {'offset_s': 3600., 'slope_s_per_mm_s': 0.} and measured[0]['command_policy'] == {'offset_s': 70., 'slope_s_per_mm_s': 14.}
    assert measured[0]['delta_v_for_policy_mm_s'] == 1.
    assert measured[0]['propellant_used_kg'] == .001
    assert not measured[0]['complete'] and parent.to_dict() == before


def test_named_ensemble_dispatch_changes_configuration_without_changing_commands():
    from mission_planner.app.registry import default_registry
    from mission_planner.domain.plans import schedule_hash
    from mission_planner.plugins.twin.uncertainty import fault_variant
    parent = check_schedule(plan(duration=84.)); before = parent.to_dict()
    variant = fault_variant(parent, [], failures=[fault()], registry=default_registry())
    assert schedule_hash(variant) != schedule_hash(parent)
    assert variant.scenario.config['dump_stabilization_failures'] == [fault()]
    assert [a.to_dict() for a in variant.actions] == [a.to_dict() for a in parent.actions]
    assert dump_feedback(variant, telemetry(variant))[1] == {'recovery:stabilize': 3600.}
    assert parent.to_dict() == before


@pytest.mark.parametrize('bad', [
    {'type': 'dump_long_stabilization', 'policy': {'offset_s': 3600., 'slope_s_per_mm_s': 0.}},
    fault() | {'factor': 2.}, fault() | {'dump_goal_ids': []},
    fault() | {'dump_goal_ids': ['recovery:stabilize']},
    fault() | {'dump_goal_ids': ['missing']}, fault() | {'dump_goal_ids': ['recovery:dump']*2},
])
def test_fault_needs_explicit_known_dump_ids(bad):
    parent = plan(); before = parent.to_dict()
    with pytest.raises(PlannerError, match='DUMP_FAULT_INVALID'):
        compile_failures(parent.scenario, [bad], schedule=parent)
    assert parent.to_dict() == before


def test_duplicate_or_past_fault_and_raw_override_are_rejected():
    parent = plan()
    with pytest.raises(PlannerError, match='DUMP_FAULT_INVALID'):
        compile_failures(parent.scenario, [fault(), fault()], schedule=parent)
    parent.scenario.config['past_until_s'] = 2.
    with pytest.raises(PlannerError, match='DUMP_FAULT_INVALID'):
        compile_failures(parent.scenario, [fault()], schedule=parent)
    parent.scenario.config['past_until_s'] = 0.
    with pytest.raises(PlannerError, match='FAULT_PARAMETER_CONFLICT'):
        validate_named_failures(parent.scenario, None, {'fault_strata': [{'failures': [fault()],
            'changes': [{'path': ['dump_stabilization_failures'], 'value': []}]}]}, schedule=parent)


def test_long_duration_does_not_replace_missing_native_impulse_or_residual_checks():
    parent = plan(duration=3600.)
    apply_failures(parent, [fault()])
    rows = telemetry(parent)
    errors, _, measured = dump_feedback(parent, rows)
    assert not errors and measured[0]['complete']
    rows[1]['rw_2'] = .1
    errors, _, measured = dump_feedback(parent, rows)
    assert 'DUMP_NOT_COMPLETED' in {v.code for v in errors} and not measured[0]['complete']
    del rows[1]['delta_v_total_m_s']
    assert 'DUMP_TELEMETRY_MISSING' in {v.code for v in dump_feedback(parent, rows)[0]}


class DumpTwin:
    """Табличный oracle состояния; время не интегрируется и физика SOAP не имитируется."""
    SCENARIOS = ('spacecraft',)
    def __init__(self):
        self.spec = engine_spec(type(self), 'twin', 'soap')

    def simulate_nominal(self, schedule, seed):
        dumps = [a for a in schedule.actions if a.kind == 'momentum_dump']
        times = sorted({0., schedule.scenario.horizon_s, *(t for a in schedule.actions for t in (a.start_s, a.get_end_s()))})
        rows = []
        for t in times:
            finished = sum(a.get_end_s() <= t for a in dumps)
            row = {'time_s': t, 'table': 'telemetry', 'delta_v_x_m_s': .001*finished,
                'delta_v_y_m_s': 0., 'delta_v_z_m_s': 0., 'delta_v_total_m_s': .001*finished,
                'propellant_used_kg': .001*finished, **{f'rw_{i+1}': 0. for i in range(4)},
                **{'omega_'+axis: 0. for axis in 'xyz'}}
            rows.append(row)
        errors, durations, measured = dump_feedback(schedule, rows)
        return TwinRunResult(name='fixture', schedule=schedule, success=not errors, telemetry=rows,
            executed_actions=[a.clone() for a in schedule.actions] if not errors else [],
            final_state={'quaternion_wxyz': schedule.scenario.config['soap_payload']['spacecraft']['quaternion'],
                'angular_velocity_body_rad_s': [0., 0., 0.], 'momentum_dumps': measured},
            feedback=DynamicConstraintFeedback(name='feedback', violations=errors, realized_durations=durations))


def fixture():
    parent = plan(duration=120.)
    parent.scenario.horizon_s, parent.scenario.time_quantum_s = 3900., 60.
    parent.scenario.config['transition'].update(duration_grid_s=[60.], max_native_evaluations=80)
    parent.scenario.config['gds'].update(iterations=20, restarts=1, repair_steps=20)
    parent.actions[0].start_s = 0.; parent.actions[0].duration_s = 60.
    parent.goals.get(parent.actions[0].goal_id).duration_s = 60.
    parent.actions[1].start_s = 60.
    parameters = {k: deepcopy(parent.actions[1].parameters[k]) for k in ('soap', 'target_quaternion_wxyz', 'pointing_tolerance_rad')}
    parameters.update(produces_observations=True, partial_science_allowed=False, bands=[], recording_streams=[])
    target_id = parent.scenario.config['sources'][0]['source_id']
    goal = ObservationGoal(name='science', target_id=target_id, kind='point', duration_s=60., resources=['spacecraft'], parameters=parameters)
    parent.goals.add(goal)
    parent.actions.append(Action(name='science', goal_id=goal.name, target_id=goal.target_id, kind=goal.kind,
        start_s=180., duration_s=60., resources=goal.resources, parameters=goal.parameters))
    parent.scenario.config['constraints'].append({'name': 'science-after-recovery', 'kind': 'hard', 'approval_state': 'released',
        'expression': {'kind': 'precedence', 'before': 'recovery:stabilize', 'after': 'science', 'min_gap_s': 0.}})
    twin = DumpTwin()
    parent = check_schedule(parent, dynamics=True, spacecraft_twin=twin)
    require_checked(parent)
    return parent, twin


def test_real_gds_expands_recovery_and_moves_dependent_science():
    parent, twin = fixture(); before = parent.to_dict()
    result = repair_case(parent, craft_registry(twin), {'event': {'at_s': 0., 'failures': [fault()]},
        'window_s': [0., 3900.], 'goal_ids': ['recovery:dump', 'recovery:stabilize', 'science']})
    require_checked(result)
    actions = {a.goal_id: a for a in result.actions}
    assert actions['recovery:stabilize'].duration_s == 3600.
    assert actions['science'].start_s >= actions['recovery:stabilize'].get_end_s()
    assert result.diagnostics['momentum_dumps'][0]['complete']
    assert parent.to_dict() == before
    # Следующее событие не должно требовать переписать уже достаточную
    # стабилизацию: длительность той же цели уже вошла в предыдущий repair.
    at = actions['recovery:stabilize'].get_end_s()
    next_case = {'event': {'at_s': at, 'failures': [{'type': 'scan_failed', 'goal_ids': ['science']}]},
        'window_s': [at, 3900.], 'goal_ids': ['science']}
    second = repair_case(result, craft_registry(twin), next_case)
    assert second.status != 'FEASIBLE'  # Обязательная наука потеряна.
    assert second.scenario.config['dump_stabilization_failures'] == [fault()]


def test_repair_cannot_expand_protected_future_and_fault_cannot_rewrite_started_dump():
    parent, twin = fixture()
    with pytest.raises(PlannerError, match='WINDOW_FEEDBACK_OUTSIDE'):
        repair_case(parent, craft_registry(twin), {'event': {'at_s': 0., 'failures': [fault()]},
            'window_s': [0., 3900.], 'goal_ids': ['science']})
    with pytest.raises(PlannerError, match='RECOVERY_EVENT_INVALID'):
        repair_case(parent, craft_registry(twin), {'event': {'at_s': 60., 'failures': [fault()]},
            'window_s': [60., 3900.], 'goal_ids': ['recovery:stabilize', 'science']})
