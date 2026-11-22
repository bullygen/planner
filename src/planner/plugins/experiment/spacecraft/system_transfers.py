"""Явный бортовой передатчик и перевод общей передачи в штатный downlink."""

import math
from copy import deepcopy

import numpy as np
from scipy.spatial.transform import Rotation

from planner.domain import ObservationGoal, TimeWindow
from planner.errors import PlannerError
from planner.physics.spacecraft.orientation import validate_virk_configuration


def transmitter_definitions(intent):
    """Проверить два физических канала, их мощности, крепления и маршруты чтения SSD."""
    values = intent.scenario.config.get("system_transmitters", {})
    if not isinstance(values, dict):
        raise PlannerError("SYSTEM_TRANSMITTER_INVALID", "Нужен словарь бортовых передатчиков")
    channels = set()
    for name, item in values.items():
        required = {
            "title",
            "channel_id",
            "rate_bps",
            "additional_power_w",
            "group_fractions",
            "mount",
            "capacity_source",
        }
        if (
            not isinstance(name, str)
            or not name.strip()
            or not isinstance(item, dict)
            or set(item) != required
            or any(
                not isinstance(item[key], str) or not item[key].strip()
                for key in ("title", "capacity_source")
            )
            or item["channel_id"] not in ("a", "b")
            or item["channel_id"] in channels
        ):
            raise PlannerError(
                "SYSTEM_TRANSMITTER_INVALID",
                "Нужны уникальный канал a/b, название и происхождение параметров",
            )
        channels.add(item["channel_id"])
        for key, positive in (("rate_bps", True), ("additional_power_w", False)):
            number = item[key]
            if (
                type(number) not in (int, float)
                or not math.isfinite(number)
                or number < 0
                or positive
                and number == 0
            ):
                raise PlannerError(
                    "SYSTEM_TRANSMITTER_INVALID", "Нужны конечные скорость и мощность", field=key
                )
        route = item["group_fractions"]
        count = len(intent.scenario.config["resources"]["storage"]["capacity_bytes"])
        if (
            not isinstance(route, list)
            or len(route) != count
            or any(type(x) not in (int, float) or not math.isfinite(x) or x < 0 for x in route)
            or not math.isclose(sum(route), 1.0, abs_tol=1e-12, rel_tol=0.0)
        ):
            raise PlannerError("STORAGE_ROUTING_INVALID", "Доли чтения по группам должны давать единицу")
        validate_virk_configuration(item["mount"])
        if "axis_drive" in item["mount"]:
            from planner.plugins.twin.spacecraft.transmitter_axes import validate_drive
            validate_drive(item["mount"])
    return deepcopy(values)


def attach_downlink_transmitter(
    intent,
    *,
    transmitter_id,
    title,
    channel_id,
    rate_bps,
    additional_power_w,
    group_fractions,
    mount,
    capacity_source,
):
    """Вернуть вход с передатчиком в опорной точке корпуса, без изменения модели SOAP.

    Матрица mount_to_body_matrix задаёт крепление, bit/s — полезную цифровую
    скорость, W — дополнительную мощность команды. Радиочастотный бюджет
    здесь не выводится из скорости или ширины луча.
    """
    result = intent.clone()
    values = transmitter_definitions(result)
    if not isinstance(transmitter_id, str) or not transmitter_id.strip() or transmitter_id in values:
        raise PlannerError("SYSTEM_TRANSMITTER_INVALID", "Передатчик уже объявлен")
    values[transmitter_id] = {
        "title": title,
        "channel_id": channel_id,
        "rate_bps": rate_bps,
        "additional_power_w": additional_power_w,
        "group_fractions": deepcopy(group_fractions),
        "mount": deepcopy(mount),
        "capacity_source": capacity_source,
    }
    result.scenario.config["system_transmitters"] = values
    transmitter_definitions(result)
    return result


def validate_transmitter_mount(item, mount):
    """Сверить размещение общего состава с креплением, используемым моделью линии."""
    rotation = Rotation.from_quat(mount["quaternion_wxyz"], scalar_first=True).as_matrix()
    if any(value != 0.0 for value in mount["position_m"]) or not np.allclose(
        rotation, item["mount"]["mount_to_body_matrix"], rtol=0.0, atol=1e-10
    ):
        raise PlannerError(
            "SYSTEM_TRANSMITTER_MOUNT_MISMATCH", "Нужны опорная точка и заданное крепление передатчика"
        )


def prepare_transfers(source, context, goals):
    """Добавить цели отправителя по общей программе; физику определяет исходный вход."""
    definitions = transmitter_definitions(source)
    lines = {row["id"]: row for row in context.system["connections"]}
    mounts = {row["instrument_id"]: row for row in context.system["mounts"]}
    for request in context.system["transfers"]:
        line = lines[request["connection_id"]]
        tx = context.endpoint(line["transmitter_id"], "transmitter")
        rx = context.endpoint(line["receiver_id"], "receiver")
        if tx["input_ref"] != context.input_ref or not tx["object_id"].startswith("transmitter:"):
            raise PlannerError("SYSTEM_TRANSFER_UNSUPPORTED", "Аппарат должен быть отправителем этой линии")
        key = tx["object_id"][12:]
        if key not in definitions or line["transmitter_id"] not in mounts:
            raise PlannerError("SYSTEM_TRANSFER_UNSUPPORTED", "Передатчик должен иметь явное крепление")
        item = definitions[key]
        validate_transmitter_mount(item, mounts[line["transmitter_id"]])
        if (
            mounts[line["transmitter_id"]]["carrier_id"] != tx.get("state_owner_component_id")
            or not rx["object_id"].startswith("station:")
            or "receiver" not in rx["identity"]
            or not isinstance(request.get("duration_s"), (int, float))
        ):
            raise PlannerError(
                "SYSTEM_TRANSFER_UNSUPPORTED", "Нужны носитель, наземный приёмник и длительность контакта"
            )
        start, end = request["window_s"]
        station = rx["object_id"][8:]
        parameters = {
            "soap": {"kind": "none"},
            "produces_observations": False,
            "compatibility_class": "downlink",
            "channel_ids": [item["channel_id"]],
            "channel_rates_bps": [item["rate_bps"]],
            "data_mode": "independent",
            "additional_power_w": item["additional_power_w"],
            "group_fractions": deepcopy(item["group_fractions"]),
            "ground_links": [
                {
                    "channel_id": item["channel_id"],
                    "station_id": station,
                    "station_ecef_m": deepcopy(rx["identity"]["ecef_m"]),
                    "mount": deepcopy(item["mount"]),
                }
            ],
        }
        goals.add(
            ObservationGoal(
                name=request["id"],
                kind="downlink_" + item["channel_id"],
                target_id=station,
                duration_s=request["duration_s"],
                windows=[TimeWindow(name="allowed", start_s=start, end_s=end)],
                resources=["brtk_" + item["channel_id"]],
                parameters=parameters,
                optional=False,
            )
        )
