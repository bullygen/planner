"""Две явно синтетические сети, один источник и общая программа."""

from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import MissionProject
from mission_planner.scenarios.antenna.antennaarray import demo_intent
from mission_planner.scenarios.composition import compose_experiment


def coordinated_system(*, shared=True, second_speed=3.0):
    project = MissionProject(name="coordinated-test")
    first = demo_intent(scan_count=1)
    first.name = "network-a"
    second = first.clone()
    second.name = "network-b"
    for station in second.scenario.config["stations"]:
        station["initial_state"]["az_deg"] = -120.0
        station["max_az_speed_deg_s"] = second_speed
    for source in (first, second):
        project.add_item(source)
    planner = MissionPlanner(project)
    components = [{"id": "target", "title": "Общая цель", "kind": "sky_source", "roles": ["target"]}]
    bindings = []
    participants = {}
    for source in (first, second):
        info = planner.run_task(source, task="inspect_system_input")
        participants[source.name] = []
        for row in info["objects"]:
            if row["stateful"]:
                identity = source.name + "-" + row["id"]
                components.append(
                    {"id": identity, "title": identity, "kind": "antenna", "roles": row["roles"]}
                )
                participants[source.name].append(identity)
                bindings.append({"component_id": identity, "input_ref": source.name, "object_id": row["id"]})
        target = next(row for row in info["objects"] if "target" in row["roles"])
        bindings.append({"component_id": "target", "input_ref": source.name, "object_id": target["id"]})
    if shared:
        observations = [
            {
                "id": "joint-first",
                "target_id": "target",
                "instrument_ids": sum(participants.values(), []),
                "window_s": [120.0, 140.0],
                "duration_s": 20.0,
            },
            {
                "id": "joint-second",
                "target_id": "target",
                "instrument_ids": sum(participants.values(), []),
                "window_s": [155.0, 175.0],
                "duration_s": 20.0,
            },
        ]
    else:
        observations = [
            {
                "id": name + "-scan",
                "target_id": "target",
                "instrument_ids": members,
                "window_s": [120.0, 140.0],
                "duration_s": 20.0,
            }
            for name, members in participants.items()
        ]
    system = compose_experiment(
        "system",
        system_id="coordinated",
        epoch_utc=first.scenario.epoch_utc,
        horizon_s=first.scenario.horizon_s,
        components=components,
        model_bindings=bindings,
        observations=observations,
        objectives=[
            {
                "name": "exposure",
                "source": "planning",
                "metric": "scheduled_time_s",
                "direction": "max",
                "unit": "s",
            }
        ],
        planning={"max_checks": 8, "iterations": 30, "restarts": 1, "repair_steps": 10},
    )
    project.add_item(system)
    return planner, system
