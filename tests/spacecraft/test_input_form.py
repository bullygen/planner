"""Физические формы сохраняются через MSB без запуска модели и скрытых demo-входов."""

from copy import deepcopy

import pytest
from msb_arch.errors import HandlerError

from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import MissionProject
from spacecraft.input_form_cases import physical_inputs


def test_physical_form_draft_contains_no_orbit_or_power_values():
    planner = MissionPlanner(MissionProject(name="empty"))
    forms = planner.get_catalogue()["input_forms"]
    assert forms["spacecraft_model"]["draft"]["scenario"]["config"] == {}
    assert forms["spacecraft_model"]["draft"]["goals"]["items"] == {}
    assert (
        forms["antenna_model"]["schema"]["properties"]["scenario"]["properties"]["config"]["properties"][
            "stations"
        ]["minItems"]
        == 1
    )
    with pytest.raises(HandlerError, match="INPUT_FORM_VALUE_INVALID"):
        planner.configure(
            planner.project, entity=forms["spacecraft_model"]["draft"], input_form="spacecraft_model"
        )


def test_save_derives_sdk_counts_and_clock_but_preserves_user_values(monkeypatch):
    body, ground, _, _ = physical_inputs()
    before = deepcopy(body)
    from mission_planner.app.registry import EngineRegistry
    from mission_planner.plugins.twin.spacecraft.soap_twin import SoapTwin

    def forbidden(*args, **kwargs):
        pytest.fail("Сохранение формы не должно исполнять SOAP или вызывать пример")

    monkeypatch.setattr(EngineRegistry, "make_example", forbidden)
    monkeypatch.setattr(SoapTwin, "simulate_nominal", forbidden)
    project = MissionProject(name="physical-inputs")
    planner = MissionPlanner(project)
    value = planner.configure(project, entity=body)
    planner.configure(project, entity=ground)
    assert body == before
    assert value.scenario.config["soap_payload"]["simulation"]["interval"] == value.scenario.horizon_s
    assert value.scenario.config["soap_payload"]["control_systems"]["reaction_wheels"]["count"] == 4
    assert (
        value.scenario.config["soap_payload"]["spacecraft"]
        == before["scenario"]["config"]["soap_payload"]["spacecraft"]
    )
    assert not value.goals.get_items()
    description = planner.run_task(value, task="inspect_system_input")
    assert {"spacecraft", "instrument:receiver", "transmitter:radio"} <= {
        row["id"] for row in description["objects"]
    }


@pytest.mark.parametrize("mutation", ["unknown_mass", "bad_quaternion", "storage_shape", "two_power_models"])
def test_incomplete_or_conflicting_physical_fields_do_not_modify_project(mutation):
    body, _, _, _ = physical_inputs()
    config = body["scenario"]["config"]
    if mutation == "unknown_mass":
        config["soap_payload"]["spacecraft"]["mass"] = None
    elif mutation == "bad_quaternion":
        config["soap_payload"]["spacecraft"]["quaternion"] = [2.0, 0.0, 0.0, 0.0]
    elif mutation == "storage_shape":
        config["resources"]["storage"]["initial_used_bytes"].pop()
    else:
        config["resources"]["solar_generation_w"] = [
            {"start_s": 0.0, "end_s": body["scenario"]["horizon_s"], "value": 1.0}
        ]
    project = MissionProject(name="invalid-input")
    planner = MissionPlanner(project)
    before = project.to_dict()
    with pytest.raises(HandlerError, match="INPUT_FORM_VALUE_INVALID"):
        planner.configure(project, entity=body)
    assert project.to_dict() == before
