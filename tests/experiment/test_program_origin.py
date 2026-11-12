"""Задание общего состава нельзя незаметно заменить в подготовленной программе."""

import pytest
from antenna.system_program_cases import observing_system
from msb_arch.errors import HandlerError

from mission_planner.app.system_programs import compile_system_program
from mission_planner.domain import ExperimentIntent, ObservationGoal, ScheduleCandidate
from mission_planner.domain.plans import intent_from_schedule
from mission_planner.domain.program_origin import validate_program_origin
from mission_planner.domain.scheduling import checked_schedule_result
from mission_planner.errors import PlannerError
from mission_planner.plugins.experiment.system_bindings import bind_system


def test_changed_native_goal_requires_recompilation_before_scheduling():
    planner, _, system = observing_system()
    program = compile_system_program(planner, bind_system(planner, system))
    program.goals.get("common-first").priority += 1.0
    with pytest.raises(HandlerError, match="SYSTEM_GOALS_CHANGED"):
        planner.schedule(program)


def test_compiled_program_does_not_keep_the_physical_input_form():
    from mission_planner.domain import Goals

    planner, source, system = observing_system()
    source.provenance["input_form"] = "antenna_model"
    source.goals = Goals(name="physical-input")
    program = compile_system_program(planner, bind_system(planner, system))
    assert {goal.name for goal in program.goals.get_items()} == {"common-first", "common-second"}
    assert "input_form" not in program.provenance
    assert source.provenance["input_form"] == "antenna_model"
    assert not source.goals.get_items()


@pytest.mark.parametrize("change", ["duration", "resource", "window", "parameters", "additional", "missing"])
def test_saving_an_edited_compiled_program_cannot_keep_old_origin(change):
    planner, _, system = observing_system()
    program = compile_system_program(planner, bind_system(planner, system))
    goal = program.goals.get("common-first")
    if change == "duration":
        goal.duration_s += 1.0
    elif change == "resource":
        goal.resources = ["another-antenna"]
    elif change == "window":
        goal.windows[0].start_s += 1.0
    elif change == "parameters":
        goal.parameters["new_condition"] = True
    elif change == "additional":
        other = goal.clone()
        other.name = "another-observation"
        program.goals.add(other)
    else:
        from mission_planner.domain import Goals

        program.goals = Goals(name="empty")
    before = planner.project.to_dict()
    with pytest.raises(HandlerError, match="SYSTEM_GOALS_CHANGED"):
        planner.configure(planner.project, entity=program.to_dict())
    assert planner.project.to_dict() == before


def test_scheduler_can_add_service_goals_and_they_survive_reconstruction():
    planner, _, system = observing_system()
    program = compile_system_program(planner, bind_system(planner, system))
    result = ScheduleCandidate(
        name="candidate", scenario=program.scenario.clone(), goals=program.goals.clone()
    )
    result.goals.add(
        ObservationGoal(
            name="service",
            kind="external_service",
            target_id="station",
            duration_s=1.0,
            parameters={"produces_observations": False},
        )
    )
    result.scenario.config['constraints'] = [{'name':'service-time','kind':'hard',
        'expression':{'kind':'formula','source':'start >= 0','goal_ids':['service']}}]
    checked_schedule_result(result, program, operation="plan")
    validate_program_origin(result)
    restored = ExperimentIntent.from_dict(intent_from_schedule(result, name="continued").to_dict())
    validate_program_origin(restored)
    validate_program_origin(restored.initial_schedule)
    assert 'service-time' in restored.provenance['system_generated_constraints']
    restored.goals.get("service").duration_s += 1.0
    with pytest.raises(PlannerError, match="SYSTEM_GOALS_CHANGED"):
        validate_program_origin(restored)


@pytest.mark.parametrize("changed", ["goal", "origin"])
def test_scheduler_cannot_rewrite_requested_goals_or_discard_their_origin(changed):
    planner, _, system = observing_system()
    program = compile_system_program(planner, bind_system(planner, system))
    result = ScheduleCandidate(
        name="candidate", scenario=program.scenario.clone(), goals=program.goals.clone()
    )
    if changed == "goal":
        result.goals.get("common-first").priority += 1.0
    else:
        result.scenario.provenance.pop("system_program")
    with pytest.raises(PlannerError, match="SYSTEM_GOALS_CHANGED|SYSTEM_PROGRAM_ORIGIN_CHANGED"):
        checked_schedule_result(result, program, operation="plan")


def test_old_program_requires_recompilation_but_direct_input_has_no_such_dependency():
    planner, source, system = observing_system()
    validate_program_origin(source)
    program = compile_system_program(planner, bind_system(planner, system))
    for stamp in (program.provenance["system_program"], program.scenario.provenance["system_program"]):
        stamp.pop("goal_identities")
    with pytest.raises(PlannerError, match="SYSTEM_PROGRAM_RECOMPILE_REQUIRED"):
        validate_program_origin(program)
    refreshed = compile_system_program(planner, bind_system(planner, system))
    validate_program_origin(refreshed)
