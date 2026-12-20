"""Две станции: общая запись либо независимые получатели; --run включает настоящие L3.

Учебные постоянные длительности транспорта заданы паспортом. Это адресный
учёт данных и механическое сопровождение, без RF-бюджета и научной генерации.
"""

import argparse
import json
from planner.errors import error_code
from planner.client.project_inputs import apply_input_versions, preparation_context, write_prepared_inputs
from copy import deepcopy
from planner import MissionPlanner, World
from planner.domain import MissionProject
from planner.plugins.experiment.experiment_system import system_product
from planner.plugins.parameters import ParameterRegistry, registry_product
from planner.plugins.experiment.antenna.instruments import attach_observing_instrument as attach_ground_instrument
from planner.plugins.experiment.antenna.system_transfers import attach_ground_receiver
from planner.plugins.experiment.data_transport.routes import configure_delivery_routes
from planner.plugins.parameter_passports import attach_passport
import math
import erfa
import numpy as np
from planner.domain import EngineProfile, ExperimentIntent, Goals, ModelSnapshot
from planner.physics.astrometry.geometry import earth_matrix, eop_values
from planner.plugins.experiment.spacecraft.system_transfers import attach_downlink_transmitter
from planner.plugins.experiment.spacecraft.system_program import attach_observing_instrument
from planner.presets.spacecraft import build_spacecraft_input


# Параметры питания, накопителей, тепловой модели и топлива:
# battery: заряд/ёмкость/резерв в Ah, напряжение в V, КПД безразмерны;
# storage: ёмкости в byte, mapping связывает полосы приёмников с накопителями;
# formatter/base_power_w: мощности в W; числа здесь — явные допущения примера;
# solar_array: эффективная электрическая площадь 8.17 m^2 задана отдельно
# от геометрических панелей SOAP; для своего аппарата согласуйте эти входы.
# thermal: температуры K, теплоёмкость J/K, площадь радиатора m^2, потоки W;
# initial_propellant_kg/propellant_reserve_kg: начальная масса и резерв топлива.
def make_observing_system():
    """Подготовить один носитель, приёмник и новое наблюдение без запуска SOAP."""
    source = build_spacecraft_input(exposure_s=3.0, scan_count=1)
    source.goals = Goals(name="no-observation-program")
    target = source.snapshot.config["sources"][0]
    target.update(mode="point", priority=1.0, scientific_value=1.0, urgency=0.0)
    contract = {
        "roll_rad": 0.0,
        "pointing_tolerance_rad": 0.0001,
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
    world = World("observing-program", title="spacecraft-observatory", model=source)
    body = world.spacecraft(name="body", title="Учебный аппарат")
    receiver = world.mount("receiver", on=body, title="Приёмник")
    star = world.source(target["source_id"], name="target", title="Учебный источник")
    world.observe(star, with_instrument=receiver, exposure=2., name="record-signal")
    system = world.build()
    project.add_item(system)
    return (MissionPlanner(project), system)


def make_downlink_system(*, latency_s=1.0, deadline_s=6.0):
    """Собрать один опыт, сохраняя три состояния наземных антенн и одно состояние КА."""
    old_planner, original = make_observing_system()
    definition = deepcopy(original.data)
    source = old_planner.project.get_item(definition["model_bindings"][0]["input_ref"])
    scene = source.snapshot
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
    from planner.physics.antenna.antenna import az_el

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
        snapshot=ModelSnapshot(
            name="ground-conditions",
            domain="antennaarray",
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
        beam_deg=1.0,
        pointing_error_deg=0.02,
        pointing_source="Учебный предел ошибки сопровождения на всём интервале",
        capacity_source="Учебная цифровая ёмкость; без RF-бюджета",
    )
    mount = {
        "mount_to_body_matrix": np.eye(3).tolist(),
        "az_limits_deg": [-360.0, 360.0],
        "el_limits_deg": [-90.0, 90.0],
        "ground_min_elevation_deg": 10.0,
        "beam_deg": 2.0,
        "axis_drive": {
            "initial_deg": [-114.75, -0.92],
            "max_speed_deg_s": [0.18, 0.12],
            "acceleration_deg_s2": [0.08, 0.06],
            "prepoint_s": 2.0,
            "source": "Учебный привод. Начальное направление на станцию в осях крепления",
        },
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
    source.snapshot.config["resources"]["storage"]["delivery_clock"] = {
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
        feed = "feed-" + name
        position = [0.0, 0.0, 0.0]
        rotation = [1.0, 0.0, 0.0, 0.0]
        ground = attach_ground_instrument(ground, instrument_id=feed, title="Приёмник " + name,
            carrier_id=name, position_m=position, quaternion_wxyz=rotation,
            observation_contract={"available": True, "unavailable": [], "exclusive_resources": ["front-end"]})
        definition["components"].extend([
            {"id": name, "title": name, "kind": "antenna", "roles": ["carrier", *(["receiver"] if name == "ground-a" else [])]},
            {"id": feed, "title": "Приёмник " + name, "kind": "receiver", "roles": ["instrument"]},
        ])
        definition["model_bindings"].extend([
            {"component_id": name, "input_ref": ground.name, "object_id": "station:" + name},
            {"component_id": feed, "input_ref": ground.name, "object_id": "instrument:" + feed},
        ])
        definition["mounts"].append({"instrument_id": feed, "carrier_id": name,
                                     "position_m": position, "quaternion_wxyz": rotation})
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
            "instrument_ids": ["feed-" + row["station_id"] for row in stations],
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
    return (MissionPlanner(project), system)


def make_experiment(*, separate_receivers=False):
    """Задать последовательные контакты, которые приносят разные части одной записи."""
    original, system = make_downlink_system()
    source = original.project.get_item("transmitting-spacecraft").clone()
    ground = original.project.get_item("ground-network").clone()
    for item in (source, ground):
        item.snapshot.horizon_s = 12.0
    source.snapshot.config["soap_payload"]["simulation"]["interval"] = 12.0
    source.snapshot.config["resources"]["base_power_w"][-1]["end_s"] = 12.0
    source.snapshot.config["system_transmitters"]["radio"]["rate_bps"] = 1000.0
    raw = deepcopy(source.snapshot.config["parameter_registry"])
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
        beam_deg=1.0,
        pointing_error_deg=0.02,
        pointing_source="Учебный предел ошибки сопровождения на всём интервале",
        capacity_source="Учебная цифровая ёмкость; без RF-бюджета",
    )
    definition = deepcopy(system.data)
    definition["system_id"] = "multistation-delivery"
    definition["horizon_s"] = 12.0
    next((row for row in definition["components"] if row["id"] == "ground-b"))["roles"].append("receiver")
    definition["connections"].append(
        {"id": "second-ground-link", "transmitter_id": "radio", "receiver_id": "ground-b"}
    )
    definition["transfers"][0].update(deadline_s=10.0)
    definition["transfers"].append(
        {
            "id": "deliver-remainder",
            "connection_id": "second-ground-link",
            "observation_ids": ["record-signal"],
            "instrument_ids": ["receiver"],
            "duration_s": 2.0,
            "deadline_s": 10.0,
        }
    )
    if separate_receivers:
        for item in (source, ground):
            item.snapshot.horizon_s = 15.0
        source.snapshot.config["soap_payload"]["simulation"]["interval"] = 15.0
        source.snapshot.config["resources"]["base_power_w"][-1]["end_s"] = 15.0
        source.snapshot.config["system_transmitters"]["radio"]["rate_bps"] = 2000.0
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
            beam_deg=1.0,
            pointing_error_deg=0.02,
            pointing_source="Учебный предел ошибки сопровождения на всём интервале",
            capacity_source="Учебная цифровая ёмкость; без RF-бюджета",
        )
        definition["horizon_s"] = 15.0
        definition["observations"].append(
            {**deepcopy(definition["observations"][0]), "id": "second-recording"}
        )
        definition["transfers"][0]["deadline_s"] = 6.0
        definition["transfers"][1].update(
            id="deliver-second", observation_ids=["second-recording"], deadline_s=12.0
        )
    experiment = system_product("two-ground-routes", definition)
    project = MissionProject(name="multistation-delivery")
    for item in (source, ground, experiment):
        project.add_item(item)
    return (MissionPlanner(project), experiment)


INPUT_VERSIONS = {}


def make_project(*, separate_receivers=False):
    """Физические входы аппарата и двух маршрутов приёма."""
    planner, _ = make_experiment(separate_receivers=separate_receivers)
    with planner:
        return apply_input_versions(planner.project, INPUT_VERSIONS)


PROJECT_CODE = {
    "format_id": "aps-project-code-2.0", "entrypoint": "main.py:main",
    "sections": {
        "project": {"symbol": "main.py:make_project", "projection": "snapshot", "versions": "INPUT_VERSIONS"},
        "program": {"symbol": "main.py:run_experiment", "projection": "regions",
            "planner_parameter": "planner", "project_parameter": "project", "region": "delivery",
            "inputs": {"world": {"entity": "two-ground-routes"}}, "graph_name": "multistation-delivery-program"},
    },
}


def run_experiment(planner, project):
    """Общий GDS размещает контакты. SOAP и приводы станций исполняют один план."""
    world = project.get_item("two-ground-routes")
    # aps:region delivery v2
    # aps:node bind
    bound = planner.run_task(world, task="bind_experiment_system")
    # aps:node program
    intent = planner.run_task(bound, task="compile_experiment_system")
    # aps:node schedule
    schedule = planner.schedule(intent)
    # aps:node check
    checked = planner.check(schedule)
    # aps:node execute
    execution = planner.simulate(checked, seed=42)
    # aps:node delivery
    final_state = planner.inspect(execution, get="final_state")
    # aps:end delivery
    return checked, execution, final_state["transfers"]


def received_bytes_by_station(execution):
    """Суммировать байты контактов по наземным станциям, включая повторы одной записи."""
    amounts = {}
    for state in execution.final_state["models"].values():
        for event in state.get("resources", {}).get("data_receiver_events", []):
            station = event["station_id"]
            amounts[station] = amounts.get(station, 0.0) + event["bytes"]
    return amounts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--run", action="store_true", help="Рассчитать общий план и адресную доставку через две станции"
    )
    parser.add_argument(
        "--separate-receivers", action="store_true", help="Две разные записи независимым получателям"
    )
    args = parser.parse_args()
    project = make_project(separate_receivers=args.separate_receivers)
    if not args.run:
        world_name = PROJECT_CODE["sections"]["program"]["inputs"]["world"]["entity"]
        print(
            "Состав:",
            project.get_item(world_name).name,
            "; независимые получатели" if args.separate_receivers else "; общий science-center",
        )
        return
    with MissionPlanner(project) as planner:
        checked, execution, transfers = run_experiment(planner, project)
    if checked.status != "FEASIBLE":
        violations = [v.to_dict() for v in checked.violations] or execution.feedback
        raise RuntimeError(f"{error_code('EXAMPLE_INFEASIBLE')}: {violations}")
    if not execution.success:
        raise RuntimeError(f"{error_code('EXAMPLE_EXECUTION_FAILED')}: {execution.feedback}")
    # Объём трафика относится к станциям. Полноту продукта и момент его получения
    # смотрим отдельно в квитанциях конечных получателей.
    print("Передано через станции, byte:", received_bytes_by_station(execution))
    print("Доставка:", transfers)
    incomplete = {name: receipt["status"] for name, receipt in transfers.items() if receipt["status"] != "DELIVERED"}
    if incomplete:
        raise RuntimeError(f"{error_code('EXAMPLE_DELIVERY_INCOMPLETE')}: Незавершённая доставка: {incomplete}")
    print("Научный L4 выключен")


if __name__ == "__main__":
    if (context := preparation_context()) is not None:
        # Подготовка отдельным заданием. В снимок входят переносимые ссылки на научные файлы проекта.
        options = json.loads(context["argv"][1]) if len(context["argv"]) == 2 else {}
        if context.get("input_refs"):
            options["file_refs"] = context["input_refs"]
        project = make_project(**options)
        bindings = {alias: row["entity"] for alias, row in PROJECT_CODE["sections"]["program"]["inputs"].items()}
        write_prepared_inputs(project, context, bindings)
    else:
        main()
