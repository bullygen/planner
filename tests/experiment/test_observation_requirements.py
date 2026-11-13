"""Индивидуальные требования сохраняются в общей и каждой нативной программе."""
from copy import deepcopy

import pytest
from antenna.system_program_cases import observing_system
from spacecraft.system_program_cases import spacecraft_observing_system, spacecraft_pair_system

from mission_planner.app.system_programs import compile_system_program
from mission_planner.app.system_requirements import apply_requirements
from mission_planner.domain.program_origin import validate_program_origin
from mission_planner.errors import PlannerError
from mission_planner.plugins.experiment.experiment_system import system_product
from mission_planner.plugins.experiment.system_bindings import bind_system
from mission_planner.plugins.experiment.system_runtime import model_programs


@pytest.mark.parametrize('factory', [spacecraft_observing_system, spacecraft_pair_system])
def test_observation_weights_and_partial_policy_reach_all_native_goals_without_mutating_sources(factory):
    planner, _, original = factory()
    before = planner.project.to_dict()
    definition = deepcopy(original.data)
    requested = dict(scientific_value=7., urgency=0., partial_science_allowed=True)
    definition['observations'][0].update(priority=3., **requested)
    program = compile_system_program(planner, bind_system(planner, system_product('individual', definition)))
    goal = program.goals.get('common-exposure')
    assert goal.priority == 3.
    assert {key: goal.parameters[key] for key in requested} == requested
    if factory is spacecraft_pair_system:
        for native, mapping in model_programs(program.scenario).values():
            goal = native.goals.get(mapping['common-exposure'][0])
            assert {key: goal.parameters[key] for key in requested} == requested
            validate_program_origin(native)
    validate_program_origin(program)
    assert planner.project.to_dict() == before
    assert 'simulate' not in planner.metrics.snapshot()


def test_individual_values_do_not_leak_to_a_second_observation_of_the_same_source():
    planner, _, original = spacecraft_observing_system()
    definition = deepcopy(original.data)
    definition['observations'].append({**deepcopy(definition['observations'][0]), 'id': 'second'})
    definition['observations'][0].update(scientific_value=0., urgency=8., partial_science_allowed=True)
    program = compile_system_program(planner, bind_system(planner, system_product('individual', definition)))
    first, second = (program.goals.get(name).parameters for name in ('common-exposure', 'second'))
    assert first['scientific_value'] == 0. and first['urgency'] == 8. and first['partial_science_allowed']
    assert second['scientific_value'] == 1. and second['urgency'] == 0. and not second['partial_science_allowed']


@pytest.mark.parametrize('requested', [dict(scientific_value=0.), dict(urgency=0.), dict(partial_science_allowed=False)])
def test_unsupported_requirement_cannot_be_silently_stored_in_an_antenna_program(requested):
    planner, _, original = observing_system()
    definition = deepcopy(original.data)
    definition['observations'][0].update(requested)
    with pytest.raises(PlannerError, match='SYSTEM_OBSERVATION_REQUIREMENT_UNSUPPORTED'):
        compile_system_program(planner, bind_system(planner, system_product('unsupported', definition)))
    assert 'simulate' not in planner.metrics.snapshot()


@pytest.mark.parametrize('field,value', [('scientific_value', -1.), ('urgency', True),
                                        ('urgency', float('nan')), ('partial_science_allowed', 1)])
def test_invalid_values_are_rejected_before_compilation(field, value):
    _, _, original = spacecraft_observing_system()
    definition = deepcopy(original.data)
    definition['observations'][0][field] = value
    with pytest.raises(PlannerError, match='EXPERIMENT_SYSTEM_INVALID'):
        system_product('invalid', definition)


def test_external_compiler_must_apply_the_requested_value_before_core_acceptance():
    planner, _, original = spacecraft_observing_system()
    program = compile_system_program(planner, bind_system(planner, original))
    definition = deepcopy(original.data)
    definition['observations'][0]['urgency'] = 12.
    with pytest.raises(PlannerError, match='SYSTEM_OBSERVATION_REQUIREMENT_UNSUPPORTED'):
        apply_requirements(program, definition, {'common-exposure': ['common-exposure']})
    program.goals.get('common-exposure').parameters['urgency'] = 12.
    apply_requirements(program, definition, {'common-exposure': ['common-exposure']})
    with pytest.raises(PlannerError, match='SYSTEM_GOALS_CHANGED'):
        validate_program_origin(program)


def test_one_requested_value_is_not_duplicated_over_multiple_native_goals():
    planner, _, original = spacecraft_observing_system()
    program = compile_system_program(planner, bind_system(planner, original))
    definition = deepcopy(original.data)
    definition['observations'][0]['scientific_value'] = 7.
    with pytest.raises(PlannerError, match='SYSTEM_OBSERVATION_REQUIREMENT_PROJECTION'):
        apply_requirements(program, definition, {'common-exposure': ['common-exposure', 'support']})


@pytest.mark.parametrize('partial,fraction', [(False, 0.), (True, .5)])
def test_compiled_requirement_changes_accounting_of_an_explicit_partial_execution(partial, fraction):
    """Синтетический вход исполнения проверяет L4; это не приёмка динамики SOAP."""
    from mission_planner.domain import Action, DynamicConstraintFeedback, ScheduleCandidate, TwinRunResult
    from mission_planner.plugins.science.spacecraft.spacecraft import SingleDishObservationEngine, SingleDishScienceEngine

    planner, _, original = spacecraft_observing_system()
    definition = deepcopy(original.data)
    definition['observations'][0].update(scientific_value=6., urgency=4., priority=2., partial_science_allowed=partial)
    program = compile_system_program(planner, bind_system(planner, system_product('partial', definition)))
    goal = program.goals.get('common-exposure')
    action = Action(name=goal.name, goal_id=goal.name, kind=goal.kind, target_id=goal.target_id,
                    start_s=3., duration_s=2., resources=goal.resources, parameters=deepcopy(goal.parameters))
    schedule = ScheduleCandidate(name='requested', scenario=program.scenario, goals=program.goals, actions=[action])
    executed = action.clone()
    executed.duration_s = 1.
    twin = TwinRunResult(name='synthetic-partial', schedule=schedule, success=False,
                        executed_actions=[executed], feedback=DynamicConstraintFeedback(name='synthetic'))
    data = SingleDishObservationEngine().generate(twin)
    science = SingleDishScienceEngine().infer(data)
    assert science.metrics['observation_completion'] == {'common-exposure': fraction}
    assert science.metrics['scientific_value'] == 6. * fraction
    assert science.metrics['completed_urgency'] == 4. * fraction
    assert science.metrics['completed_priority'] == 2. * fraction
    assert science.metrics['predicted_snr'] is None and science.fidelity == 'proxy'
