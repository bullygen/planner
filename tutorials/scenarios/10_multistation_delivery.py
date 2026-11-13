"""Две станции: общая запись либо независимые получатели; --run включает настоящие L3.

Учебные постоянные длительности транспорта заданы паспортом. Это адресный
учёт данных и механическое сопровождение, без RF-бюджета и научной генерации.
"""

import argparse
from copy import deepcopy

from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import MissionProject
from mission_planner.plugins.experiment.experiment_system import system_product
from mission_planner.plugins.parameters import ParameterRegistry, registry_product
from mission_planner.scenarios.antenna.system_transfers import attach_ground_receiver
from mission_planner.scenarios.data_transport.routes import configure_delivery_routes
from mission_planner.scenarios.parameter_passports import attach_passport


import math
import erfa
import numpy as np
from mission_planner.domain import EngineProfile, ExperimentIntent, Goals, ScenarioSnapshot
from mission_planner.physics.astrometry.geometry import earth_matrix, eop_values
from mission_planner.scenarios.spacecraft.system_transfers import attach_downlink_transmitter
from mission_planner.scenarios.composition import compose_experiment
from mission_planner.scenarios.spacecraft.spacecraft import demo_intent
from mission_planner.scenarios.spacecraft.system_program import attach_observing_instrument


def make_observing_system():
    """Подготовить один носитель, приёмник и новое наблюдение без запуска SOAP."""
    source = demo_intent(exposure_s=3.0, scan_count=1)
    # От учебной фабрики нужны физические условия. Программа задаётся ниже
    # единственный раз через observations, без второй спрятанной demo-цели.
    source.goals = Goals(name="no-observation-program")
    target = source.scenario.config["sources"][0]
    target.update(mode="point", priority=1.0, scientific_value=1.0, urgency=0.0)
    contract = {
        "roll_rad": 0.0,
        "pointing_tolerance_rad": 1e-4,
        "partial_science_allowed": False,
        "instrument": {
            "name": "synthetic-receiver",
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
    source.name = "spacecraft-conditions"
    project = MissionProject(name="mounted-instrument")
    project.add_item(source)
    system = compose_experiment(
        "observing-program",
        system_id="spacecraft-observatory",
        epoch_utc=source.scenario.epoch_utc,
        horizon_s=source.scenario.horizon_s,
        components=[
            {"id": "body", "title": "Учебный аппарат", "kind": "spacecraft", "roles": ["carrier"]},
            {"id": "receiver", "title": "Приёмник", "kind": "receiver", "roles": ["instrument"]},
            {"id": "target", "title": "Учебный источник", "kind": "sky_source", "roles": ["target"]},
        ],
        model_bindings=[
            {"component_id": "body", "input_ref": source.name, "object_id": "spacecraft"},
            {"component_id": "receiver", "input_ref": source.name, "object_id": "instrument:receiver"},
            {
                "component_id": "target",
                "input_ref": source.name,
                "object_id": "source:" + target["source_id"],
            },
        ],
        mounts=[
            {
                "instrument_id": "receiver",
                "carrier_id": "body",
                "position_m": [0.0, 0.0, 0.0],
                "quaternion_wxyz": [1.0, 0.0, 0.0, 0.0],
            }
        ],
        observations=[
            {
                "id": "record-signal",
                "target_id": "target",
                "instrument_ids": ["receiver"],
                "window_s": [3.0, 5.0],
                "duration_s": 2.0,
            }
        ],
    )
    project.add_item(system)
    return MissionPlanner(project), system


def make_downlink_system(*, latency_s=1.0, deadline_s=6.0, science_start_s=6.0):
    """Собрать один опыт, сохраняя три состояния наземных антенн и одно состояние КА."""
    old_planner, original = make_observing_system()
    definition = deepcopy(original.data)
    source = old_planner.project.get_item(definition["model_bindings"][0]["input_ref"])
    scene = source.scenario
    rotation = earth_matrix(scene.epoch_utc, 0.0, *eop_values(scene.config))
    position = np.array(scene.config["soap_payload"]["spacecraft"]["state_vector"][:3]) * 1000.0
    terrestrial = rotation @ position
    longitude = math.atan2(terrestrial[1], terrestrial[0]) - 0.4
    latitude = max(-1.2, min(1.2, math.atan2(terrestrial[2], math.hypot(*terrestrial[:2])) - 0.15))
    xyz = erfa.gd2gc(1, longitude, latitude, 0.0)
    direction = position - rotation.T @ xyz
    direction /= np.linalg.norm(direction)
    target = {
        "source_id": "ground-star",
        "frame": "ICRF",
        "ra_rad": math.atan2(direction[1], direction[0]) % (2 * math.pi),
        "dec_rad": math.asin(direction[2]),
    }
    # Направление начального источника в локальной системе станции, по тем же EOP.
    from mission_planner.physics.antenna.antenna import az_el

    station = {
        "station_id": "ground-a",
        "ecef_m": xyz.tolist(),
        "az_limits_deg": [-180.0, 540.0],
        "el_limits_deg": [5.0, 90.0],
        "min_elevation_deg": 10.0,
        "max_az_speed_deg_s": 10.0,
        "max_el_speed_deg_s": 10.0,
        "az_acceleration_deg_s2": 5.0,
        "el_acceleration_deg_s2": 5.0,
        "settle_s": 0.1,
        "visibility_numerics": {"angular_speed_bound_rad_s": 0.01},
    }
    azimuth, elevation = az_el(target, station, scene.epoch_utc, 0.0, eop_values(scene.config))
    station["initial_state"] = {"az_deg": azimuth, "el_deg": elevation}
    stations = [{**deepcopy(station), "station_id": name} for name in ("ground-a", "ground-b", "ground-c")]
    ground = ExperimentIntent(
        name="ground-network",
        goals=Goals(name="empty"),
        scenario=ScenarioSnapshot(
            name="ground-conditions",
            scenario="antennaarray",
            epoch_utc=scene.epoch_utc,
            horizon_s=scene.horizon_s,
            time_quantum_s=1.0,
            sandbox=True,
            profile=EngineProfile(name="ground", twin="antenna"),
            config={
                "stations": stations,
                "sources": [target],
                "eop": deepcopy(scene.config["eop"]),
                "minimum_stations_per_science_scan": 3,
                "scan_duration_range_s": [1.0, 3.0],
                "geometry_step_s": 0.5,
            },
        ),
    )
    ground = attach_ground_receiver(
        ground,
        station_id="ground-a",
        capacity_bps=2000.0,
        capacity_source="Учебная цифровая ёмкость; без RF-бюджета",
    )
    mount = {
        "mount_to_body_matrix": np.eye(3).tolist(),
        "az_limits_deg": [-360.0, 360.0],
        "el_limits_deg": [-90.0, 90.0],
        "ground_min_elevation_deg": 10.0,
        "beam_deg": 2.0,
        "attitude_knowledge_deg": 0.01,
        "rate_knowledge_deg_s": 0.001,
        "max_direction_rate_deg_s": 0.25,
    }
    source = attach_downlink_transmitter(
        source,
        transmitter_id="radio",
        title="Учебный передатчик",
        channel_id="a",
        rate_bps=2000.0,
        additional_power_w=2.0,
        group_fractions=[1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
        mount=mount,
        capacity_source="Учебный цифровой поток",
    )
    registry = ParameterRegistry.from_dict(
        {
            "schema_version": "parameter-registry-1.0",
            "registry_id": "transport",
            "configuration_id": "joint-example",
            "revision": 1,
            "model_fidelity": "parameter_only",
            "validity_scope": "structural",
            "parameters": [
                {
                    "parameter_id": "latency",
                    "label": "Заданный срок транспорта",
                    "quantity": "time",
                    "unit": "s",
                    "value": latency_s,
                    "parameter_bounds": [0.0, 100.0],
                    "source_kind": "synthetic",
                    "calibration_status": "not_calibrated",
                    "coverage": ["joint-example"],
                    "model_assumptions": ["Constant logical transport latency; not propagation solver"],
                    "source_url_or_ref": "declared_in_this_example",
                    "retrieval_date": "2026-01-01",
                    "unknown_reason": None,
                }
            ],
        }
    )
    source = attach_passport(source, registry_product(registry))
    source.name = "transmitting-spacecraft"
    source.scenario.config["resources"]["storage"]["delivery_clock"] = {
        "model": "common_receiver_constant_delay",
        "receiver_id": "ground-a",
        "latency_parameter": "latency",
    }
    for binding in definition["model_bindings"]:
        binding["input_ref"] = source.name
    definition["components"].append(
        {"id": "radio", "title": "Передатчик", "kind": "radio", "roles": ["transmitter"]}
    )
    definition["model_bindings"].append(
        {"component_id": "radio", "input_ref": source.name, "object_id": "transmitter:radio"}
    )
    definition["mounts"].append(
        {
            "instrument_id": "radio",
            "carrier_id": "body",
            "position_m": [0.0, 0.0, 0.0],
            "quaternion_wxyz": [1.0, 0.0, 0.0, 0.0],
        }
    )
    for item in stations:
        name = item["station_id"]
        roles = ["carrier", "instrument", *(["receiver"] if name == "ground-a" else [])]
        definition["components"].append({"id": name, "title": name, "kind": "antenna", "roles": roles})
        definition["model_bindings"].append(
            {"component_id": name, "input_ref": ground.name, "object_id": "station:" + name}
        )
    definition["components"].append(
        {"id": "ground-star", "title": "Цель наземного скана", "kind": "sky_source", "roles": ["target"]}
    )
    definition["model_bindings"].append(
        {"component_id": "ground-star", "input_ref": ground.name, "object_id": "source:ground-star"}
    )
    definition["observations"].append(
        {
            "id": "ground-scan",
            "target_id": "ground-star",
            "instrument_ids": ["ground-a", "ground-b", "ground-c"],
            "window_s": [science_start_s, science_start_s + 1.0],
            "duration_s": 1.0,
        }
    )
    definition["connections"] = [{"id": "downlink", "transmitter_id": "radio", "receiver_id": "ground-a"}]
    definition["transfers"] = [
        {
            "id": "deliver-recording",
            "connection_id": "downlink",
            "observation_ids": ["record-signal"],
            "instrument_ids": ["receiver"],
            "window_s": [3.0, 6.0],
            "duration_s": 2.0,
            "deadline_s": deadline_s,
        }
    ]
    definition["objectives"] = [
        {
            "name": "exposure",
            "metric": "scheduled_time_s",
            "source": "planning",
            "direction": "max",
            "unit": "s",
        }
    ]
    definition["planning"] = {
        "max_checks": 6,
        "max_grid_cells": 100,
        "iterations": 8,
        "restarts": 1,
        "repair_steps": 8,
    }
    definition["system_id"] = "common-downlink"
    system = system_product("joint-experiment", definition)
    project = MissionProject(name="joint-downlink")
    for item in (source, ground, system):
        project.add_item(item)
    return MissionPlanner(project), system


def make_experiment(*, separate_receivers=False):
    """Задать последовательные контакты, которые приносят разные части одной записи."""
    original, system = make_downlink_system()
    source = original.project.get_item("transmitting-spacecraft").clone()
    ground = original.project.get_item("ground-network").clone()
    for item in (source, ground):
        item.scenario.horizon_s = 12.0
    source.scenario.config["soap_payload"]["simulation"]["interval"] = 12.0
    source.scenario.config["resources"]["base_power_w"][-1]["end_s"] = 12.0
    source.scenario.config["system_transmitters"]["radio"]["rate_bps"] = 1000.0
    raw = deepcopy(source.scenario.config["parameter_registry"])
    raw["parameters"].append(
        {
            **deepcopy(raw["parameters"][0]),
            "parameter_id": "latency-b",
            "value": 2.0,
            "label": "Учебный срок транспорта второй станции",
        }
    )
    source = attach_passport(source, registry_product(ParameterRegistry.from_dict(raw)))
    source = configure_delivery_routes(
        source,
        {
            "ground-a": {"receiver_id": "science-center", "latency_parameter": "latency"},
            "ground-b": {"receiver_id": "science-center", "latency_parameter": "latency-b"},
        },
    )
    source.name = "transmitting-spacecraft"
    ground = attach_ground_receiver(
        ground,
        station_id="ground-b",
        capacity_bps=1000.0,
        capacity_source="Учебная цифровая ёмкость; без RF-бюджета",
    )
    definition = deepcopy(system.data)
    definition["system_id"] = "multistation-delivery"
    definition["horizon_s"] = 12.0
    definition["observations"][1]["window_s"] = [10.0, 11.0]
    next(row for row in definition["components"] if row["id"] == "ground-b")["roles"].append("receiver")
    definition["connections"].append(
        {"id": "second-ground-link", "transmitter_id": "radio", "receiver_id": "ground-b"}
    )
    definition["transfers"][0].update(window_s=[3.0, 5.0], deadline_s=10.0)
    definition["transfers"].append(
        {
            "id": "deliver-remainder",
            "connection_id": "second-ground-link",
            "observation_ids": ["record-signal"],
            "instrument_ids": ["receiver"],
            "window_s": [6.0, 8.0],
            "duration_s": 2.0,
            "deadline_s": 10.0,
        }
    )
    if separate_receivers:
        for item in (source, ground):
            item.scenario.horizon_s = 15.0
        source.scenario.config["soap_payload"]["simulation"]["interval"] = 15.0
        source.scenario.config["resources"]["base_power_w"][-1]["end_s"] = 15.0
        source.scenario.config["system_transmitters"]["radio"]["rate_bps"] = 2000.0
        source = configure_delivery_routes(
            source,
            {
                "ground-a": {"receiver_id": "receiver-a", "latency_parameter": "latency"},
                "ground-b": {"receiver_id": "receiver-b", "latency_parameter": "latency-b"},
            },
        )
        ground = attach_ground_receiver(
            ground,
            station_id="ground-b",
            capacity_bps=2000.0,
            capacity_source="Учебная цифровая ёмкость; без RF-бюджета",
        )
        definition["horizon_s"] = 15.0
        definition["observations"][1]["window_s"] = [13.0, 14.0]
        definition["observations"].append(
            {**deepcopy(definition["observations"][0]), "id": "second-recording", "window_s": [6.0, 8.0]}
        )
        definition["transfers"][0]["deadline_s"] = 6.0
        definition["transfers"][1].update(
            id="deliver-second", observation_ids=["second-recording"], window_s=[8.0, 10.0], deadline_s=12.0
        )
    experiment = system_product("two-ground-routes", definition)
    project = MissionProject(name="multistation-delivery")
    for item in (source, ground, experiment):
        project.add_item(item)
    return MissionPlanner(project), experiment


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--run", action="store_true", help="Рассчитать общий план и адресную доставку через две станции"
    )
    parser.add_argument(
        "--separate-receivers", action="store_true", help="Две разные записи независимым получателям"
    )
    args = parser.parse_args()
    planner, system = make_experiment(separate_receivers=args.separate_receivers)
    if not args.run:
        print(
            "Состав:",
            system.name,
            "; независимые получатели" if args.separate_receivers else "; общий science-center",
        )
        return
    result = planner.run_task(system, task="evaluate_experiment_system", repair_limit=0)
    if not result.feasible:
        raise RuntimeError([v.to_dict() for v in result.schedule.violations])
    state = result.twin.final_state["models"]["transmitting-spacecraft"]["resources"]
    amounts = {}
    for row in state["data_receiver_events"]:
        amounts[row["station_id"]] = amounts.get(row["station_id"], 0.0) + row["bytes"]
    expected = 500.0 if args.separate_receivers else 250.0
    assert amounts == {"ground-a": expected, "ground-b": expected}, amounts
    for name, receipt in result.twin.final_state["transfers"].items():
        receiver, instant = ("receiver-a", 6.0) if name == "deliver-recording" else ("receiver-b", 12.0)
        if not args.separate_receivers:
            receiver, instant = "science-center", 10.0
        assert receipt["status"] == "DELIVERED" and receipt["receiver_id"] == receiver
        assert receipt["products"][0]["received_at_s"] == instant
    print("Передано через станции, byte:", amounts)
    print("Доставка:", result.twin.final_state["transfers"])
    print("Научный L4 выключен")


if __name__ == "__main__":
    main()
