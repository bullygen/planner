"""Подготовка point-наблюдения для реального SOAP API; нативный расчёт — отдельный контроль."""

from copy import deepcopy

import pytest

from planner.runtime.system.programs import compile_system_program
from planner.errors import PlannerError
from planner.plugins.experiment.experiment_system import system_product
from planner.plugins.experiment.system_bindings import bind_system, read_bound_system
from tests.planner.spacecraft.system_program_cases import spacecraft_observing_system, spacecraft_pair_system


def test_instrument_uses_body_state_and_new_program_replaces_old_goals():
    planner, source, system = spacecraft_observing_system()
    before = source.to_dict()
    bound = bind_system(planner, system)
    report = read_bound_system(bound, require_complete=True)
    instrument = next(row for row in report["assignments"] if row["component_id"] == "instrument:receiver")
    assert not instrument["stateful"] and instrument["state_owner_component_id"] == "spacecraft"
    result = compile_system_program(planner, bound)
    (goal,) = result.goals.get_items()
    assert goal.name == "common-exposure" and goal.duration_s == 2.0
    assert goal.resources == ["spacecraft", "receiver"]
    assert goal.parameters["additional_power_w"] == 2.0
    assert goal.parameters["recording_streams"][0]["sample_rate_hz"] == 1000.0
    assert goal.parameters["soap"] == {"kind": "stop"}
    twin=planner.registry.resolve('twin',source.scenario)
    assert twin.configuration_unit(['system_instruments','receiver','observation_contract',
        'instrument','additional_power_w'],source.scenario)=='W'
    assert result.scenario.profile.twin == "soap"
    assert result.provenance["system_program"]["observation_goals"] == {
        "common-exposure": ["common-exposure"]
    }
    assert source.goals.get_items()[0].name == "point-0" and source.to_dict() == before


def test_point_receiver_keeps_world_and_selected_body_in_sync():
    from planner.authoring import point_receiver

    planner, first, system = spacecraft_pair_system()
    with planner:
        second = planner.project.get_item("second-spacecraft")
        original = first.to_dict(), deepcopy(system.data["mounts"][0])
        rotation = [0., 0., 1., 0.]
        point_receiver(system, second, "receiver", title="Второй", measurement=None,
                       quaternion_wxyz=iter(rotation))
        detector = second.scenario.config["system_instruments"]["receiver"]
        world_rotation = system.data["mounts"][1]["quaternion_wxyz"]
        assert world_rotation == detector["mount"]["quaternion_wxyz"] == rotation
        assert world_rotation is not detector["mount"]["quaternion_wxyz"]
        assert original == (first.to_dict(), system.data["mounts"][0])
        saved = system.to_dict(), second.to_dict()
        with pytest.raises(PlannerError, match="1403_SYSTEM_INSTRUMENT_INVALID"):
            point_receiver(system.data, second, "receiver", title="Ошибка", measurement=None,
                           quaternion_wxyz=[0., 0., 0., 0.])
        assert (system.to_dict(), second.to_dict()) == saved


def test_common_scheduler_reserves_each_instrument_and_its_body():
    planner, source, system = spacecraft_pair_system()
    program = compile_system_program(planner, bind_system(planner, system))
    assert program.scenario.profile.scheduler == "system_gds"
    (goal,) = program.goals.get_items()
    assert set(goal.resources) == {
        "spacecraft",
        "instrument:receiver",
        "second:spacecraft",
        "second:instrument:receiver",
    }
    programs = program.scenario.config["system_programs"]
    assert set(programs) == {source.name, "second-spacecraft"}
    for record in programs.values():
        assert record["observation_goals"] == {"common-exposure": ["common-exposure"]}


@pytest.mark.parametrize(
    "change,code",
    [
        ("mount", "1404_SYSTEM_INSTRUMENT_MOUNT_MISMATCH"),
        ("offset", "1405_SYSTEM_INSTRUMENT_OFFSET_UNSUPPORTED"),
        ("axis", "1399_SYSTEM_INSTRUMENT_AXIS_MISMATCH"),
        ("mode", "1434_SYSTEM_PROGRAM_OBSERVATION_UNSUPPORTED"),
        ("unknown", "1424_SYSTEM_PROGRAM_CONFIGURATION_UNSUPPORTED"),
        ("old_science_mask", "1424_SYSTEM_PROGRAM_CONFIGURATION_UNSUPPORTED"),
    ],
)
def test_unmodeled_changes_are_rejected_before_soap(change, code):
    planner, source, system = spacecraft_observing_system()
    source = planner.project.get_item(source.name)
    definition = deepcopy(system.data)
    if change == "mount":
        definition["mounts"][0]["position_m"][0] = 1.0
    elif change == "offset":
        source.scenario.config["system_instruments"]["receiver"]["mount"]["position_m"][0] = 1.0
        definition["mounts"][0]["position_m"][0] = 1.0
    elif change == "axis":
        source.scenario.config["orientation"]["telescope_axis_body"] = [0.0, 1.0, 0.0]
    elif change == "mode":
        source.scenario.config["sources"][0]["mode"] = "scan_bkna"
    elif change=='old_science_mask':
        source.scenario.config['science']={'failed_scans':['point-0']}
    else:
        source.scenario.config["unknown_old_rule"] = {"goal_id": "point-0"}
    bound = bind_system(planner, system_product("changed", definition))
    with pytest.raises(PlannerError, match=code):
        compile_system_program(planner, bound)
