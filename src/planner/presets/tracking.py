"""Учебный радиотелескоп GP2, двухосный передатчик и общая станция приёма."""
from planner import World
from planner.presets.spacecraft import build_spacecraft_input
import math
from copy import deepcopy
import erfa
import numpy as np
from planner import MissionPlanner
from planner.domain import EngineProfile, ExperimentIntent, Goals, MissionProject, ScenarioSnapshot
from planner.physics.astrometry.geometry import earth_matrix, eop_values
from planner.plugins.experiment.experiment_system import system_product
from planner.plugins.parameters import ParameterRegistry, registry_product
from planner.plugins.experiment.antenna.instruments import attach_observing_instrument as attach_ground_instrument
from planner.plugins.experiment.antenna.system_transfers import attach_ground_receiver
from planner.plugins.parameter_passports import attach_passport
from planner.plugins.experiment.spacecraft.system_transfers import attach_downlink_transmitter
from planner.plugins.experiment.spacecraft.system_program import attach_observing_instrument


def receiver_spacecraft():
    """Подготовить один носитель, приёмник и новое наблюдение без запуска SOAP."""
    source = build_spacecraft_input(exposure_s=3.0, scan_count=1)
    source.goals = Goals(name="no-observation-program")
    target = source.scenario.config["sources"][0]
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
    return source


def receiver_world(source):
    """Build the initial science pointing and retain the labels of the teaching instrument."""
    world = World("observing-program", title="spacecraft-observatory", model=source)
    body = world.spacecraft(name="body", title="Учебный аппарат")
    receiver = world.mount("receiver", on=body, title="Приёмник")
    source_id = source.scenario.config["sources"][0]["source_id"]
    target = world.source(source_id, name="target", title="Учебный источник")
    world.observe(target, with_instrument=receiver, exposure=2., name="record-signal")
    return world.build()


def delivery_order(system):
    """Каждый передатчик считывает готовую запись своего приёмника."""
    return [{"name": f"{observation}-before-{transfer['id']}", "kind": "hard",
             "expression":{"kind":"precedence", "before":observation, "after":transfer["id"]}}
            for transfer in system["transfers"] for observation in transfer["observation_ids"]]


def tracking_station(*, latency_s=1.0, deadline_s=6.0, science_start_s=None, ground_scan=True):
    """Собрать один опыт, сохраняя три состояния наземных антенн и одно состояние КА."""
    source = receiver_spacecraft()
    definition = receiver_world(source).data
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
    stations = [{**deepcopy(station), "station_id": name} for name in (("ground-a", "ground-b", "ground-c") if ground_scan else ("ground-a",))]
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
                "minimum_stations_per_science_scan": len(stations),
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
    if ground_scan:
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
        if science_start_s is not None:
            definition["observations"][-1]["start_s"] = science_start_s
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
    definition["constraints"] = delivery_order(definition)
    return source, ground, definition


def prepare_pointing(craft, ground, number):
    """Начать с другого направления, развернуть корпус SOAP и независимо навести двухосную антенну связи."""
    from planner.physics.spacecraft.orientation import attitude_for_target, virk_geometry_batch

    scene = craft.scenario
    config = scene.config
    body = config["soap_payload"]["spacecraft"]
    sky = config["sources"][0]
    ra, dec = sky["ra_rad"] + math.radians(.25 if number == 1 else .18), sky["dec_rad"]
    direction = [math.cos(dec)*math.cos(ra), math.cos(dec)*math.sin(ra), math.sin(dec)]
    body["quaternion"] = attitude_for_target(direction, [1.,0.,0.], [0.,0.,1.], 0.)
    config["transition"]["idle_hold_parameters"] = {"additional_power_w":0.}
    mount = config["system_transmitters"]["radio"]["mount"]
    station = ground.scenario.config["stations"][0]
    view, = virk_geometry_batch([body["quaternion"]], [np.array(body["state_vector"][:3])*1000.],
        station["ecef_m"], scene.epoch_utc, [0.], eop_values(config), mount)
    az, el = min(view["mount_solutions_deg"], key=lambda pair: abs(pair[0]))
    mount["axis_drive"] = {"initial_deg":[az-1.5, el+0.5], "max_speed_deg_s":[0.18,0.12],
        "acceleration_deg_s2":[0.08,0.06], "prepoint_s":scene.horizon_s,
        "source":"Учебные пределы двух осей в системе крепления корпуса"}


def shared_station_array(*, horizon_s, ground_scan=True, initial_slew=True, separation_km=1., latency_s=1.):
    """Configure two GP2 telescopes and a common receiving station for the given horizon.

    With ground_scan enabled, the teaching network also supplies an independent three-station scan.
    Science sources, scan lengths, delivery dates and the processing program belong to the caller.
    """
    source, ground, definition = tracking_station(ground_scan=ground_scan, latency_s=latency_s)
    for item in (source, ground):
        item.scenario.horizon_s = horizon_s
    source.scenario.config["resources"]["base_power_w"][-1]["end_s"] = horizon_s
    source.scenario.config["soap_payload"]["simulation"]["interval"] = horizon_s
    second = source.clone()
    second.name = "second-spacecraft"
    second.scenario.config["soap_payload"]["spacecraft"]["state_vector"][0] += separation_km
    definition["horizon_s"] = horizon_s
    definition["observations"][0]["instrument_ids"].append("second-receiver")
    names = {"body": "second-body", "receiver": "second-receiver", "radio": "second-radio"}
    for item in list(definition["components"]):
        if item["id"] in names:
            definition["components"].append({**deepcopy(item), "id": names[item["id"]]})
    for row in list(definition["model_bindings"]):
        if row["input_ref"] == source.name:
            definition["model_bindings"].append(
                {
                    **row,
                    "component_id": names.get(row["component_id"], row["component_id"]),
                    "input_ref": second.name,
                }
            )
    for row in list(definition["mounts"]):
        if row["carrier_id"] not in names:
            continue
        definition["mounts"].append(
            {
                **deepcopy(row),
                "instrument_id": names[row["instrument_id"]],
                "carrier_id": names[row["carrier_id"]],
            }
        )
    definition["connections"].append(
        {"id": "second-link", "transmitter_id": "second-radio", "receiver_id": "ground-a"}
    )
    labels = {"body": "КА-1", "receiver": "Приёмник GP2, КА-1", "radio": "Передающая антенна, КА-1",
              "second-body": "КА-2", "second-receiver": "Приёмник GP2, КА-2", "second-radio": "Передающая антенна, КА-2"}
    sky = source.scenario.config["sources"][0]
    labels["target"] = f"Точечный источник GP2 (α {math.degrees(sky['ra_rad']):.2f}°, δ {math.degrees(sky['dec_rad']):+.2f}°, ICRF)"
    for component in definition["components"]:
        component["title"] = labels.get(component["id"], component["title"])
    if initial_slew:
        for number, craft in enumerate((source, second), start=1):
            prepare_pointing(craft, ground, number)
        # Ground drive slews from its declared park position before the first contact.
        for station in ground.scenario.config["stations"]:
            station["initial_state"]["az_deg"] -= 2.
    definition["planning"].update(max_grid_cells=2000, iterations=40, restarts=2, repair_steps=35)
    return [source, second, ground], definition


def recording_cycles(definition, *, rounds, first_deadline_s, cycle_s=20.):
    """Repeat the science exposure and request one downlink per telescope and cycle."""
    # У обоих бортов одна возможность связи после записи и один срок доставки.
    # Только GDS назначает порядок и моменты контактов с общей станцией.
    first_contact = definition["transfers"][0]
    if len(definition["transfers"]) == 1:
        definition["transfers"].append({**deepcopy(first_contact), "id":"deliver-second",
            "connection_id":"second-link", "instrument_ids":["second-receiver"]})
    for contact in definition["transfers"]:
        contact["deadline_s"] = first_deadline_s
    # Каждый новый контакт доставляет запись именно своего цикла.
    observations = tuple(definition["observations"])
    transfers = tuple(definition["transfers"])
    for number in range(1, rounds):
        shift = cycle_s * number
        suffix = "-" + str(number + 1)
        for row in observations:
            definition["observations"].append({**deepcopy(row), "id": row["id"] + suffix})
        for row in transfers:
            definition["transfers"].append({**deepcopy(row), "id": row["id"] + suffix,
                "observation_ids": [name + suffix for name in row["observation_ids"]],
                "deadline_s": row["deadline_s"] + shift})
    definition["constraints"] = delivery_order(definition)

def make_observing_system():
    source = receiver_spacecraft()
    world = receiver_world(source)
    project = MissionProject(name="mounted-instrument")
    for item in (source, world):
        project.add_item(item)
    return MissionPlanner(project), world


def make_experiment(*, latency_s=1., deadline_s=6., science_start_s=None):
    """Собрать один носитель, один канал связи и наземный скан."""
    source, ground, system = tracking_station(latency_s=latency_s, deadline_s=deadline_s, science_start_s=science_start_s)
    world = system_product("joint-experiment", system)
    project = MissionProject(name="joint-downlink")
    for item in (source, ground, world):
        project.add_item(item)
    return MissionPlanner(project), world



def make_pair_experiment(*, rounds=1, first_delivery_deadline_s=77., acquisition_s=None):
    """Два разных состояния аппаратов, совместная запись и последовательный приём."""
    if type(rounds) is not int or rounds < 1:
        raise ValueError("Нужно положительное число циклов записи и передачи")
    # Сохранённые вызовы передавали добавочное время до первого срока доставки.
    if acquisition_s is not None:
        if acquisition_s < 0:
            raise ValueError("Добавочное время сеанса должно быть неотрицательным")
        first_delivery_deadline_s = 15. + acquisition_s
    if not math.isfinite(first_delivery_deadline_s) or first_delivery_deadline_s <= 0.:
        raise ValueError("Срок поступления первой записи должен быть положительным")
    cycle_s = 20.
    horizon = first_delivery_deadline_s + (rounds-1)*cycle_s + 5.
    # Состояния двух спутников разнесены на 1 км вдоль оси X геоцентрической системы.
    models, definition = shared_station_array(horizon_s=horizon, separation_km=1., initial_slew=acquisition_s != 0.)
    # У обоих бортов одна возможность связи после записи и один срок доставки.
    # Только GDS назначает порядок и моменты контактов с общей станцией.
    recording_cycles(definition, rounds=rounds, first_deadline_s=first_delivery_deadline_s, cycle_s=cycle_s)
    pair = system_product("two-spacecraft", definition)
    project = MissionProject(name="shared-receiver")
    for item in (*models, pair):
        project.add_item(item)
    return (MissionPlanner(project), pair)


def set_session_horizon(project, world, horizon_s):
    """Keep antenna, spacecraft simulation and power accounting on the same interval."""
    world['horizon_s'] = horizon_s
    for name in {row['input_ref'] for row in world['model_bindings']}:
        scene = project.get_item(name).scenario
        config = scene.config
        if 'soap_payload' in config:
            config['resources']['base_power_w'][-1]['end_s'] = horizon_s
            config['soap_payload']['simulation']['interval'] = horizon_s
            for transmitter in config.get('system_transmitters', {}).values():
                drive = transmitter['mount']['axis_drive']
                if drive.get('prepoint_s') == scene.horizon_s:
                    drive['prepoint_s'] = horizon_s
        scene.horizon_s = horizon_s
