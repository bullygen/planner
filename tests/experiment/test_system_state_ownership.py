"""Прибор использует состояние носителя; проверки привязки не запускают физику."""

from copy import deepcopy
from dataclasses import replace

import pytest

from experiment.binding_cases import prepared
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.errors import PlannerError
from mission_planner.plugins.experiment.experiment_system import system_product
from mission_planner.plugins.experiment.system_bindings import bind_system, read_bound_system
from mission_planner.plugins.experiment.antenna.system_inputs import describe_antenna_input


def describe_with_feed(source):
    result = describe_antenna_input(source)
    result["objects"].append(
        {
            "id": "feed",
            "title": "Объявленный прибор",
            "roles": ["instrument"],
            "stateful": False,
            "state_owner_id": result["objects"][0]["id"],
            "identity": {"kind": "binding-test"},
        }
    )
    return result


def attached_input():
    planner, source, product = prepared()
    plugins = tuple(
        replace(
            plugin,
            system_inputs=tuple(
                replace(adapter, describe=describe_with_feed) if adapter.name == "antenna_input" else adapter
                for adapter in plugin.system_inputs
            ),
        )
        for plugin in planner.registry.application_plugins()
    )
    planner = MissionPlanner(planner.project, plugins=plugins)
    value = deepcopy(product.data)
    value["components"].append(
        {"id": "receiver", "title": "Прибор", "kind": "receiver", "roles": ["instrument"]}
    )
    value["mounts"] = [
        {
            "instrument_id": "receiver",
            "carrier_id": "antenna-0",
            "position_m": [0.0, 0.0, 0.0],
            "quaternion_wxyz": [1.0, 0.0, 0.0, 0.0],
        }
    ]
    # Прибор намеренно указан раньше своего носителя.
    value["model_bindings"].insert(
        0, {"component_id": "receiver", "input_ref": source.name, "object_id": "feed"}
    )
    return planner, source, value


def test_attached_instrument_reuses_one_explicit_model_state():
    planner, source, value = attached_input()
    report = read_bound_system(bind_system(planner, system_product("mounted", value)), require_complete=True)
    row = next(item for item in report["assignments"] if item["component_id"] == "receiver")
    assert row["stateful"] is False
    assert row["state_owner_component_id"] == "antenna-0"
    assert report["stateful_inputs"] == [source.name]
    assert not report["physical_inputs_checked"]


def test_instrument_binding_alone_does_not_turn_model_into_a_static_catalogue():
    planner, source, value = attached_input()
    value["model_bindings"] = value["model_bindings"][:1]
    report = read_bound_system(bind_system(planner, system_product("missing-owner", value)))
    assert report["stateful_inputs"] == [source.name] and not report["reference_inputs"]
    assert not report["bindings_complete"]
    assert "station:synthetic-0" in report["unclaimed_model_objects"][source.name]
    assert report["assignments"][0]["state_owner_component_id"] is None


def test_instrument_cannot_be_owned_by_two_independent_inputs():
    planner, source, value = attached_input()
    other = source.clone()
    other.name = "other-model"
    planner.project.add_item(other)
    value["model_bindings"].append({**value["model_bindings"][0], "input_ref": other.name})
    with pytest.raises(PlannerError, match="SYSTEM_BINDING_MULTIPLE_STATES"):
        bind_system(planner, system_product("duplicate-owner", value))
