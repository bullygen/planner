"""Связанные процедуры SD/SVLBI в миссии: короткий GDS, L3 fixture и настоящий L4."""

from copy import deepcopy

import pytest

from mission_planner.app.registry import default_registry
from mission_planner.app.routines import default_routine_registry
from mission_planner.domain import ConstraintSpec, ExperimentIntent, Goals, RoutineDefinition
from mission_planner.domain.plans import require_checked
from mission_planner.domain.routine_conditions import first_termination
from mission_planner.domain.routines import validate_routine_bindings
from mission_planner.errors import PlannerError
from mission_planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
from mission_planner.plugins.science.spacecraft.spacecraft_mission import MissionObservationEngine
from mission_planner.plugins.science.spacecraft.spacecraft_mission import MissionScienceEngine
from mission_planner.scenarios.spacecraft.spacecraft_sessions import import_fixed_session
from scenarios.test_fixed_svlbi_sessions import inputs
from scenarios.test_fixed_svlbi_sessions import refined
from scenarios.test_fixed_svlbi_sessions import TwinFixture
from application.test_routines import SCHEMA


def bind_goal(obj, goal, *, definition_name, start=None, abort=None):
    """Компиляция стандартной процедуры без подделки её provenance."""
    constraints = {}
    for name, expression in (('entry', None if start is None else f'start == {start!r}'),
                             ('finish', None if abort is None else f'time >= {abort!r}')):
        if expression is not None:
            constraints[name] = ConstraintSpec(name=name, kind='hard', expression={'kind': 'formula', 'source': expression},
                                               units={'start' if name == 'entry' else 'time': 's'})
    definition = RoutineDefinition(name=definition_name, kind=goal.kind, compiler_id='soap_action',
        scenarios=[obj.scenario.scenario], parameters_schema=SCHEMA, nominal_duration_model='explicit_duration_s',
        resource_effect_model='spacecraft_resources', state_effect_model='soap_attitude', simulator_action='stop',
        science_hook=obj.scenario.profile.observation, effects={},
        preconditions=['entry'] if start is not None else [], abort_conditions=['finish'] if abort is not None else [])
    empty = ExperimentIntent(name='compile', scenario=obj.scenario.clone(), goals=Goals(name='empty'))
    created = default_routine_registry().instantiate(definition, empty, name=goal.name, target_id=goal.target_id,
        parameters={'duration_s': goal.duration_s, 'resources': list(goal.resources), 'action_parameters': deepcopy(goal.parameters)},
        windows=[w.to_dict() for w in goal.windows], priority=goal.priority, optional=goal.optional,
        constraints=constraints, engines=default_registry())
    goal.parameters, goal.provenance = created.goals.get(goal.name).parameters, created.goals.get(goal.name).provenance
    obj.scenario.config['routine_definitions'] = created.scenario.config['routine_definitions']
    return definition


def bound_inputs():
    mission, source = inputs(science=True)
    sd = mission.goals.get_items()[0]
    bind_goal(mission, sd, definition_name='single-dish-procedure')
    science = next(a for a in source.actions if a.kind == 'science_scan')
    bind_goal(source, source.goals.get(science.goal_id), definition_name='svlbi-procedure',
              start=science.start_s, abort=science.start_s + 1.)
    source = GdsScheduler(TwinFixture()).plan(ExperimentIntent(name='bound-session', scenario=source.scenario,
                                                             goals=source.goals, seed=source.scenario.seed))
    require_checked(source)
    return mission, source, science.goal_id, science.start_s


def test_transfer_recompiles_both_contexts_preserves_clock_and_runs_separate_l4():
    mission, source, goal_id, original_start = bound_inputs()
    original = mission.to_dict(), source.to_dict()
    imported = import_fixed_session(mission, source, session_id='session-one', name='imported')
    assert (mission.to_dict(), source.to_dict()) == original
    restored = type(imported).from_dict(imported.to_dict())
    validate_routine_bindings(restored)
    restored.scenario.profile.outer = 'another-search'
    restored.scenario.profile.scheduler = 'another-scheduler'
    validate_routine_bindings(restored)
    restored.scenario.profile = imported.scenario.profile.clone()
    assert set(restored.scenario.config['routine_definitions']) == {'single-dish-procedure', 'svlbi-procedure'}
    assert set(restored.blocks[0].node.routine_definitions) == {'svlbi-procedure'}
    transferred = restored.goals.get('session-one:' + goal_id)
    assert transferred.parameters['routine_clock_origin_s'] == 10.
    assert transferred.provenance['routine']['execution_context']['observation'] == 'mission_observation'
    assert transferred.provenance['routine']['source_binding'] == source.goals.get(goal_id).provenance['routine']
    plan, execution = refined(restored)
    validate_routine_bindings(plan)
    action = next(a for a in plan.actions if a.goal_id == transferred.name)
    assert action.start_s == original_start + 10.
    assert action.parameters['routine_clock_origin_s'] == 10.
    event = first_termination(plan, lambda action, rule, entry: [
        {'time_s': action.start_s + dt, 'values': {}, 'units': {}} for dt in (0., 1.)])
    assert event['time_s'] == original_start + 11.
    assert event['values']['time'] == original_start + 1.
    observer = MissionObservationEngine()
    for _, view, _ in observer._scopes(execution):
        validate_routine_bindings(view.schedule)
    result = MissionScienceEngine().infer(observer.generate(execution))
    assert result.metrics['completed_goals'] == 1
    assert result.metrics['svlbi:session-one:observations'] > 0
    from mission_planner.plugins.twin.spacecraft.spacecraft_routine_monitor import monitor_spacecraft
    observed = execution.clone()
    observed.telemetry += [dict(table='telemetry', time_s=action.start_s + dt,
                                omega_x=0., omega_y=0., omega_z=0.) for dt in (0., 1., 2.)]
    # Заданный ресурсный отсчёт на границе изолирует монитор от интегратора.
    observed.feedback.resource_profiles = [{'time_s': event['time_s'], 'battery_charge_ah': 50.}]
    stopped = monitor_spacecraft(plan, observed)
    assert stopped.final_state['time_s'] == event['time_s']
    assert stopped.final_state['resources']['battery_charge_ah'] == 50.
    assert not stopped.success and not any(a.start_s >= event['time_s'] for a in stopped.executed_actions)
    assert stopped.feedback.violations[-1].code == 'ROUTINE_ABORT'


@pytest.mark.parametrize('change', ['profile', 'clock'])
def test_changed_execution_profile_or_clock_requires_recompile(change):
    mission, source, goal_id, _ = bound_inputs()
    imported = import_fixed_session(mission, source, session_id='session-one', name='imported')
    if change == 'profile':
        imported.scenario.profile.config['single_dish_profile']['observation'] = 'another-science'
    else:
        imported.goals.get('session-one:' + goal_id).parameters['routine_clock_origin_s'] = 0.
    with pytest.raises(PlannerError, match='ROUTINE_RECOMPILE_REQUIRED'):
        validate_routine_bindings(imported)


def test_missing_installed_compiler_rejects_transfer_without_mutation():
    from mission_planner.app.routines import RoutineRegistry
    mission, source, _, _ = bound_inputs()
    original = mission.to_dict(), source.to_dict()
    with pytest.raises(PlannerError, match='ROUTINE_TRANSFER_UNSUPPORTED'):
        import_fixed_session(mission, source, session_id='session-one', name='invalid', routines=RoutineRegistry())
    assert (mission.to_dict(), source.to_dict()) == original


def test_public_task_keeps_existing_frozen_sd_procedure_and_revalidates_its_context():
    from mission_planner.app.manipulator import MissionPlanner
    from mission_planner.domain import Action, BlockContract, BlockPlacement, MissionProject, PlanNode
    from mission_planner.domain.hierarchy import configuration_hash, node_hash, validate_node
    mission, source, _, _ = bound_inputs()
    goal = mission.goals.get_items()[0]
    local_goals = Goals(name='block-goals')
    local_goals.add(goal.clone())
    node = PlanNode(name='sd-block', level='block', mode='FROZEN', goals=local_goals,
        actions=[Action(name=goal.name, goal_id=goal.name, target_id=goal.target_id, kind=goal.kind,
            start_s=0., duration_s=3., resources=goal.resources, parameters=deepcopy(goal.parameters))],
        routine_definitions=deepcopy(mission.scenario.config['routine_definitions']),
        contract=BlockContract(name='sd-contract', duration={'nominal': 3.},
                               validated_config_hashes=[configuration_hash(mission.scenario)]))
    node.provenance['content_hash'] = node_hash(node)
    validate_node(node)
    mission.blocks = [BlockPlacement(name='sd-block', node=node, start_s=80.,
        action_map={goal.name: goal.name}, goal_map={goal.name: goal.name}, created_goal_ids=[goal.name])]
    project = MissionProject(name='composition')
    project.add_item(mission); project.add_item(source)
    planner = MissionPlanner(project)
    imported = planner.run_task(project.get_item(mission.name), task='import_fixed_session',
                               source_schedule_name=source.name, session_id='session-one')
    validate_routine_bindings(imported)
    transferred = imported.blocks[0].node
    validate_node(transferred)
    assert transferred.provenance['content_hash'] != node.provenance['content_hash']
    assert transferred.actions[0].to_dict() == node.actions[0].to_dict()
    assert transferred.contract.validated_config_hashes == []
    assert transferred.goals.get(goal.name).provenance == imported.goals.get(goal.name).provenance
    assert project.get_item(mission.name).blocks[0].node.to_dict() == node.to_dict()


def test_compiler_cannot_change_physical_contract_while_rebinding():
    from mission_planner.app.routines import RoutineRegistry
    from mission_planner.plugins.scheduler.spacecraft.spacecraft_routines import SoapActionRoutine

    class ChangedDuration(SoapActionRoutine):
        def recompile_bound(self, definition, goal, scenario, *, engines):
            result = super().recompile_bound(definition, goal, scenario, engines=engines)
            result.duration_s += 1.
            return result

    mission, source, _, _ = bound_inputs()
    registry = RoutineRegistry()
    registry.register(ChangedDuration())
    with pytest.raises(PlannerError, match='ROUTINE_TRANSFER_CHANGED'):
        import_fixed_session(mission, source, session_id='session-one', name='invalid', routines=registry)


def test_checker_rejects_different_action_clock():
    from mission_planner.plugins.scheduler.checker import check_schedule
    mission, source, goal_id, _ = bound_inputs()
    imported = import_fixed_session(mission, source, session_id='session-one', name='imported')
    plan, _ = refined(imported)
    next(a for a in plan.actions if a.goal_id == 'session-one:' + goal_id).parameters.pop('routine_clock_origin_s')
    result = check_schedule(plan)
    assert 'ROUTINE_CLOCK_MISMATCH' in {v.code for v in result.violations}
