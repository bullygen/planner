"""Общие передачи сохраняют участников, занятость и смысл срока доставки."""

from copy import deepcopy
from pathlib import Path
from runpy import run_path

import pytest

from planner.runtime.system.programs import compile_system_program
from planner.domain import Action, DynamicConstraintFeedback, ScheduleCandidate, TwinRunResult
from planner.errors import PlannerError
from planner.plugins.experiment.data_transport.system_transfers import assess_delivery
from planner.plugins.experiment.experiment_system import system_product
from planner.plugins.experiment.design.bindings import bind_system
from planner.plugins.experiment.design.programs import (
    model_programs,
    project_schedule,
    transfer_program,
)
from planner.plugins.twin.spacecraft.spacecraft_resources import spacecraft_resource_trace


def example():
    path = Path(__file__).resolve().parents[3] / "tutorials/scenarios/09_system_downlink.py"
    return run_path(str(path))["make_experiment"]()


def test_station_routes_select_explicit_logical_receiver_of_each_transfer():
    path = Path(__file__).resolve().parents[3] / 'tutorials/scenarios/10_multistation_delivery.py'
    planner, system = run_path(str(path))['make_experiment']()
    program = compile_system_program(planner, bind_system(planner, system))
    links = transfer_program(program.scenario)
    assert {row['station_id'] for row in links.values()} == {'ground-a', 'ground-b'}
    assert {row['delivery_receiver_id'] for row in links.values()} == {'science-center'}
    assert len({row['sender'] for row in links.values()}) == 1
    del planner.project.get_item('transmitting-spacecraft').scenario.config['resources']['storage']['delivery_clock']['routes']['ground-b']
    with pytest.raises(PlannerError, match='SYSTEM_DELIVERY_ROUTE_MISSING'):
        compile_system_program(planner, bind_system(planner, system))


def test_common_resources_allow_simultaneous_recording_and_transmission_but_share_ground_drive():
    planner, system = example()
    before = {item.name: deepcopy(item.to_dict()) for item in planner.project.get_items()}
    program = compile_system_program(planner, bind_system(planner, system))
    goals = {goal.name: goal for goal in program.goals.get_items()}
    assert set(goals["record-signal"].resources).isdisjoint(goals["deliver-recording"].resources)
    assert set(goals["ground-scan"].resources) & set(goals["deliver-recording"].resources) == {"ground-a"}
    assert {item.name: item.to_dict() for item in planner.project.get_items()} == before
    local_programs = model_programs(program.scenario)
    assert local_programs["transmitting-spacecraft"][0].goals.get("deliver-recording").kind == "downlink_a"
    assert local_programs["ground-network"][0].goals.get("deliver-recording").kind == "receive"
    for start in (3.0, 4.0):
        common = goals["deliver-recording"]
        plan = ScheduleCandidate(
            name="common",
            scenario=program.scenario,
            goals=program.goals,
            actions=[
                Action(
                    name=common.name,
                    goal_id=common.name,
                    kind=common.kind,
                    target_id=common.target_id,
                    start_s=start,
                    duration_s=common.duration_s,
                    resources=common.resources,
                )
            ],
        )
        for native, mapping in local_programs.values():
            projected, reverse = project_schedule(plan, native, mapping)
            assert [(action.start_s, action.duration_s) for action in projected.actions] == [(start, 2.0)]
            assert reverse["deliver-recording"] == "deliver-recording"


@pytest.mark.parametrize("replacement", [None, {}, {"bad": {}}])
def test_removing_or_changing_link_does_not_bypass_frozen_program(replacement):
    planner, system = example()
    program = compile_system_program(planner, bind_system(planner, system))
    if replacement is None:
        del program.scenario.config["system_transfers"]
        del program.scenario.config["system_transfers_hash"]
    else:
        program.scenario.config["system_transfers"] = replacement
    with pytest.raises(PlannerError, match="SYSTEM_TRANSFERS_CHANGED"):
        transfer_program(program.scenario)


def test_observation_and_transfer_cannot_have_the_same_identity():
    _, system = example()
    system.data["transfers"][0]["id"] = system.data["observations"][0]["id"]
    with pytest.raises(PlannerError, match="EXPERIMENT_SYSTEM_INVALID"):
        system_product("conflicting", system.data)


@pytest.mark.parametrize("field", ["duration_s", "receiver"])
def test_missing_contact_duration_or_receiver_is_explicitly_rejected(field):
    planner, system = example()
    if field == "duration_s":
        del system.data["transfers"][0]["duration_s"]
    else:
        del planner.project.get_item("ground-network").scenario.config["stations"][0]["receiver"]
    with pytest.raises(PlannerError, match="SYSTEM_TRANSFER_UNSUPPORTED|SYSTEM_BINDINGS_INCOMPLETE"):
        compile_system_program(planner, bind_system(planner, system))


def test_hidden_line_input_is_not_silently_ignored():
    planner, system = example()
    system.data["connections"][0]["input_ref"] = "unimplemented-link-physics"
    with pytest.raises(PlannerError, match="SYSTEM_LINK_INPUT_UNSUPPORTED"):
        compile_system_program(planner, bind_system(planner, system))


def test_link_cannot_combine_two_different_earth_rotations():
    planner, system = example()
    planner.project.get_item("ground-network").scenario.config["eop"]["dut1_s"] += 0.1
    with pytest.raises(PlannerError, match="SYSTEM_EARTH_ORIENTATION_MISMATCH"):
        compile_system_program(planner, bind_system(planner, system))


def test_declared_radio_mount_must_match_model_geometry():
    planner, system = example()
    mount = next(item for item in system.data["mounts"] if item["instrument_id"] == "radio")
    mount["position_m"] = [1.0, 0.0, 0.0]
    with pytest.raises(PlannerError, match="SYSTEM_TRANSMITTER_MOUNT_MISMATCH"):
        compile_system_program(planner, bind_system(planner, system))


def delivered_case():
    from tests.planner.spacecraft.test_delivery_clock import plan_with_clock

    plan = plan_with_clock()
    _, _, state = spacecraft_resource_trace(plan)
    execution = TwinRunResult(
        name="analytic-fifo",
        schedule=plan,
        success=True,
        feedback=DynamicConstraintFeedback(name="none"),
        executed_actions=[plan.actions[0].clone()],
        final_state={"resources": state},
    )
    link = {"station_id": "earth", "request": {"observation_ids": ["observe"], "deadline_s": 4.0}}
    return execution, link


@pytest.mark.parametrize(
    "case,expected",
    [
        ("on_time", "DELIVERED"),
        ("late", "LATE"),
        ("unknown_clock", "UNKNOWN"),
        ("other_receiver", "UNKNOWN"),
        ("shortened", "NOT_DELIVERED"),
        ("missing", "NOT_DELIVERED"),
    ],
)
def test_delivery_means_whole_requested_product_at_the_right_receiver_by_deadline(case, expected):
    execution, link = delivered_case()
    if case == "late":
        link["request"]["deadline_s"] = 3.9
    elif case == "unknown_clock":
        execution.final_state["resources"]["data_delivery_clock"]["status"] = "UNKNOWN"
    elif case == "other_receiver":
        link["station_id"] = "unrelated"
    elif case == "shortened":
        execution.executed_actions[0].duration_s = 1.0
    elif case == "missing":
        execution.executed_actions = []
    result = assess_delivery(link, execution, {"observe": ["observe"]})
    assert result["status"] == expected


def test_shared_plan_projects_each_spacecraft_slew_onto_its_own_body():
    from planner.plugins.experiment.design.programs import model_programs
    source = Path(__file__).resolve().parents[3]/'tutorials/scenarios/09_system_downlink.py'
    project = run_path(str(source))['make_project']()
    from planner import MissionPlanner
    with MissionPlanner(project) as planner:
        world = project.get_item('two-spacecraft')
        program = planner.prepare(world)
        models = model_programs(program.scenario)
        checked = planner.schedule(program)
        execution = planner.simulate(checked)
        assert execution.success
        controls = execution.provenance['model_controls']
        required = {}
        for name in ('transmitting-spacecraft', 'second-spacecraft'):
            local_goals = models[name][1]['record-signal']
            turns = [a for a in controls[name] if a['parameters'].get('transition_to') in local_goals]
            assert len(turns) == 1
            turn = turns[0]
            assert turn['parameters']['pointing_at_end']
            assert turn['provenance']['native_duration']['is_observed']
            required[name] = turn['duration_s']
        assert required['transmitting-spacecraft'] != required['second-spacecraft']
