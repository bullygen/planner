"""Допуск передачи по подтверждённому сопровождению наземного приёмника.

Это разрешение контроллера на заданные интервалы и скорость, а не расчёт
радиолинии или свидетельство физического получения пакетов.
"""

import math
from copy import deepcopy

from planner.domain import DataProduct, TwinRunResult
from planner.domain.plans import require_checked, schedule_hash
from planner.errors import PlannerError
from planner.plugins.science.astrometry.trajectories import input_trajectory
from planner.storage.local_project_store import digest

RECEPTION_FORMAT = "receiver-admission-1.0"


def trajectory_geometry_hash(trajectory):
    """Идентичность числовой орбиты без имени расчёта, породившего таблицу."""
    data = trajectory.to_dict()
    data.pop("provenance", None)
    return digest(data)


def read_receiver_admission(product):
    """Проверить сохранность допуска; содержимое возвращается независимой копией."""
    if not isinstance(product, DataProduct) or product.format_id != RECEPTION_FORMAT:
        raise PlannerError("RECEIVER_ADMISSION_INVALID", "Нужен сохранённый допуск приёмника")
    data = product.data
    if product.provenance.get("admission_hash") != digest(data):
        raise PlannerError("RECEIVER_ADMISSION_CHANGED", "Допуск изменён после расчёта")
    required = {
        "epoch_utc",
        "horizon_s",
        "sender_schedule_hash",
        "trajectory_hash",
        "geometry_hash",
        "max_gap_s",
        "station_id",
        "station_ecef_m",
        "capacity_bps",
        "capacity_source",
        "intervals_s",
        "receiver_schedule_hash",
        "receiver_execution_hash",
        "scope",
    }
    if data.get("intervals_s"):
        required.add("receiver_beam_margin_deg")
        margin = data.get("receiver_beam_margin_deg")
        if type(margin) not in (int, float) or not math.isfinite(margin) or not 0 <= margin <= 90:
            raise PlannerError("RECEIVER_EXECUTION_REQUIRED", "Повторите сопровождение с проверкой приёмного луча")
    if set(data) != required or data["scope"] != "same_time_tracking_permission":
        raise PlannerError("RECEIVER_ADMISSION_INVALID", "Неверные поля или область допуска")
    for key in ("horizon_s", "max_gap_s", "capacity_bps"):
        value = data[key]
        if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
            raise PlannerError(
                "RECEIVER_ADMISSION_INVALID", "Нужен положительный конечный параметр", field=key
            )
    for key in required - {"horizon_s", "max_gap_s", "capacity_bps", "intervals_s", "station_ecef_m", "receiver_beam_margin_deg"}:
        if not isinstance(data[key], str) or not data[key].strip():
            raise PlannerError("RECEIVER_ADMISSION_INVALID", "Нужно непустое текстовое поле", field=key)
    xyz = data["station_ecef_m"]
    if (
        not isinstance(xyz, list)
        or len(xyz) != 3
        or any(type(x) not in (int, float) or not math.isfinite(x) for x in xyz)
    ):
        raise PlannerError("RECEIVER_ADMISSION_INVALID", "Нужны три координаты станции в метрах")
    intervals = data["intervals_s"]
    if not isinstance(intervals, list):
        raise PlannerError("RECEIVER_ADMISSION_INVALID", "Интервалы должны быть списком")
    previous = 0.0
    for row in intervals:
        if (
            not isinstance(row, list)
            or len(row) != 2
            or any(type(t) not in (int, float) or not math.isfinite(t) for t in row)
            or not previous <= row[0] < row[1] <= data["horizon_s"]
        ):
            raise PlannerError(
                "RECEIVER_ADMISSION_INVALID", "Интервалы должны идти по времени без пересечений"
            )
        previous = row[1]
    return deepcopy(data)


def receiver_admission(name, execution, trajectory, *, target_id, station_id, capacity_bps, capacity_source):
    """Получить интервалы разрешённой передачи из результата антенного L3.

    ``capacity_bps`` — явная суммарная ёмкость приёмника, bit/s;
    ``capacity_source`` объясняет происхождение этого числа. Световое время,
    радиочастотный бюджет и потери пакетов здесь не вычисляются. Пустой список
    контактов явно запрещает поток на всём горизонте. Ошибка модели не является
    таким запретом: неподтверждённый результат отвергается.
    """
    if (
        not isinstance(execution, TwinRunResult)
        or not execution.success
        or execution.feedback.violations
        or execution.schedule.scenario.scenario != "antennaarray"
    ):
        raise PlannerError("RECEIVER_EXECUTION_REQUIRED", "Нужен успешный расчёт наземного сопровождения")
    require_checked(execution.schedule)
    orbit = input_trajectory(trajectory)
    scene = execution.schedule.scenario
    stamp = execution.provenance.get("target_trajectories", {}).get(target_id, {})
    sender_hash = orbit.provenance.get("schedule_hash")
    if (
        stamp.get("identity") != orbit.identity
        or not isinstance(sender_hash, str)
        or not sender_hash
        or scene.epoch_utc != orbit.epoch_utc
    ):
        raise PlannerError(
            "RECEIVER_TRAJECTORY_MISMATCH",
            "Нужна именно траектория, использованная при сопровождении, и её расписание",
        )
    stations = [row for row in scene.config["stations"] if row["station_id"] == station_id]
    if len(stations) != 1:
        raise PlannerError("RECEIVER_STATION_MISMATCH", "Нужна единственная станция из расчёта сопровождения")
    planned = [
        a
        for a in execution.schedule.actions
        if a.kind == "receive" and a.target_id == target_id and a.resources == [station_id]
    ]
    actual = {a.name: a for a in execution.executed_actions}
    if len(actual) != len(execution.executed_actions) or any(
        a.name not in actual or a.to_dict() != actual[a.name].to_dict() for a in planned
    ):
        raise PlannerError(
            "RECEIVER_EXECUTION_REQUIRED", "Не подтверждены точные интервалы и участники контактов"
        )
    data = {
        "epoch_utc": scene.epoch_utc,
        "horizon_s": scene.horizon_s,
        "sender_schedule_hash": sender_hash,
        "trajectory_hash": orbit.identity,
        "geometry_hash": trajectory_geometry_hash(orbit),
        "max_gap_s": orbit.max_gap_s,
        "station_id": station_id,
        "station_ecef_m": deepcopy(stations[0]["ecef_m"]),
        "capacity_bps": capacity_bps,
        "capacity_source": capacity_source,
        "intervals_s": sorted([[a.start_s, a.get_end_s()] for a in planned]),
        "receiver_schedule_hash": schedule_hash(execution.schedule),
        "receiver_execution_hash": digest(execution.to_dict()),
        "scope": "same_time_tracking_permission",
    }
    if planned:
        from planner.physics.antenna.antenna import receiver_beam_margin
        margin = receiver_beam_margin(stations[0])
        confirmed = {(row.get("action_id"), row.get("time_s"), row.get("end_s")) for row in execution.telemetry
                     if row.get("station_id") == station_id and row.get("receiver_beam_margin_deg") == margin}
        if margin < 0 or any((a.name, a.start_s, a.get_end_s()) not in confirmed for a in planned):
            raise PlannerError("RECEIVER_EXECUTION_REQUIRED", "Не подтверждено наведение приёмного луча на всём интервале")
        data["receiver_beam_margin_deg"] = margin
    product = DataProduct(
        name=name, format_id=RECEPTION_FORMAT, data=data, provenance={"admission_hash": digest(data)}
    )
    read_receiver_admission(product)
    return product
