"""Короткий SOAP-вход и явный синтетический прибор для проверки общей программы."""

from copy import deepcopy

from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import MissionProject
from mission_planner.plugins.experiment.experiment_system import system_product
from mission_planner.scenarios.composition import compose_experiment
from mission_planner.scenarios.spacecraft.spacecraft import demo_intent
from mission_planner.scenarios.spacecraft.system_program import attach_observing_instrument


def spacecraft_observing_system():
    source = demo_intent(exposure_s=3.0, scan_count=1)
    source.scenario.config["sources"][0].update(mode="point", priority=1.0, scientific_value=1.0, urgency=0.0)
    contract = {
        "roll_rad": 0.0,
        "pointing_tolerance_rad": 1e-4,
        "partial_science_allowed": False,
        "instrument": {
            "name": "synthetic-radio-receiver",
            "provenance": {"synthetic": True},
            "exclusive_resources": ["receiver"],
            "additional_power_w": 2.0,
            "bands": ["GP2"],
            "recording_streams": [
                {
                    "sample_rate_hz": 1000.0,
                    "bits_per_sample": 2,
                    "streams": 1,
                    "representation": "real",
                    "group_fractions": [1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
                }
            ],
        },
    }
    source = attach_observing_instrument(
        source,
        instrument_id="receiver",
        title="Учебный приёмник",
        position_m=[0.0, 0.0, 0.0],
        quaternion_wxyz=[1.0, 0.0, 0.0, 0.0],
        observation_contract=contract,
    )
    source.name = "physical-spacecraft"
    project = MissionProject(name="spacecraft-composition")
    project.add_item(source)
    planner = MissionPlanner(project)
    description = planner.run_task(source, task="inspect_system_input")
    components = [
        {
            "id": row["id"],
            "title": row["title"],
            "roles": row["roles"],
            "kind": "spacecraft"
            if row["stateful"]
            else "receiver"
            if "state_owner_id" in row
            else "sky_source",
        }
        for row in description["objects"]
    ]
    bindings = [
        {"component_id": row["id"], "input_ref": source.name, "object_id": row["id"]}
        for row in description["objects"]
    ]
    system = compose_experiment(
        "observing-program",
        system_id="spacecraft-with-receiver",
        epoch_utc=source.scenario.epoch_utc,
        horizon_s=source.scenario.horizon_s,
        components=components,
        model_bindings=bindings,
        mounts=[
            {
                "instrument_id": "instrument:receiver",
                "carrier_id": "spacecraft",
                "position_m": [0.0, 0.0, 0.0],
                "quaternion_wxyz": [1.0, 0.0, 0.0, 0.0],
            }
        ],
        observations=[
            {
                "id": "common-exposure",
                "target_id": "source:synthetic-point",
                "instrument_ids": ["instrument:receiver"],
                "window_s": [3.0, 5.0],
                "duration_s": 2.0,
            }
        ],
    )
    project.add_item(system)
    return planner, source, system


def spacecraft_pair_system():
    """Два синтетических аппарата одной эпохи; общий скан, отдельные нагрузки."""
    planner, source, system = spacecraft_observing_system()
    second = source.clone()
    second.name = "second-spacecraft"
    # Разные орбитальные состояния требуют разных входов нативной динамики.
    second.scenario.config["soap_payload"]["spacecraft"]["state_vector"][0] += 1.0
    second.scenario.config["system_instruments"]["receiver"]["observation_contract"]["instrument"][
        "additional_power_w"
    ] = 3.0
    planner.project.add_item(second)
    value = deepcopy(system.data)
    for component in system.data["components"]:
        if "target" in component["roles"]:
            value["model_bindings"].append(
                {"component_id": component["id"], "input_ref": second.name, "object_id": component["id"]}
            )
        else:
            value["components"].append({**deepcopy(component), "id": "second:" + component["id"]})
            value["model_bindings"].append(
                {
                    "component_id": "second:" + component["id"],
                    "input_ref": second.name,
                    "object_id": component["id"],
                }
            )
    value["mounts"].append(
        {
            **deepcopy(value["mounts"][0]),
            "instrument_id": "second:instrument:receiver",
            "carrier_id": "second:spacecraft",
        }
    )
    value["observations"][0]["instrument_ids"].append("second:instrument:receiver")
    value["objectives"] = [
        {
            "name": "exposure",
            "metric": "scheduled_time_s",
            "source": "planning",
            "direction": "max",
            "unit": "s",
        }
    ]
    value["planning"] = {"iterations": 20, "restarts": 1, "repair_steps": 10, "max_checks": 4}
    combined = system_product("two-spacecraft", value)
    planner.project.add_item(combined)
    return planner, source, combined
