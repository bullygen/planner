"""Применение допуска наземных станций к каналам бортового накопителя."""

import math

from planner.domain.plans import schedule_hash
from planner.errors import PlannerError
from planner.plugins.twin.spacecraft.radio.links import channel_bindings
from planner.plugins.experiment.data_transport.reception import read_receiver_admission


def checked_admissions(schedule, inputs):
    """Проверить и скопировать допуски для исходной программы до запуска SOAP."""
    bindings = {}
    if inputs is None:
        return None, bindings
    if not isinstance(inputs, dict):
        raise PlannerError("RECEIVER_ADMISSION_INVALID", "Укажите допуск для каждой станции в словаре по station_id")
    receivers = {key: read_receiver_admission(value) for key, value in inputs.items()}
    used = set()
    identity = schedule_hash(schedule)
    for key, data in receivers.items():
        if key != data["station_id"]:
            raise PlannerError("RECEIVER_STATION_MISMATCH", "Имя входа должно совпадать с ID станции")
        if (data["sender_schedule_hash"] != identity or data["epoch_utc"] != schedule.snapshot.epoch_utc
                or data["horizon_s"] != schedule.snapshot.horizon_s):
            raise PlannerError("RECEIVER_PLAN_MISMATCH", "Допуск выдан для другого расписания или часов аппарата")
    for action in schedule.actions:
        if not action.kind.startswith("downlink"):
            continue
        bindings[id(action)] = channel_bindings(action, required=True, stations_required=True)
        for channel in bindings[id(action)]:
            station = channel["station_id"]
            used.add(station)
            if station not in receivers:
                raise PlannerError("RECEIVER_ADMISSION_MISSING", "Нет допуска для станции", station_id=station)
            channel_id = channel["channel_id"]
            positions = [link.get("station_ecef_m") for link in action.parameters["ground_links"]
                         if link.get("station_id") == station and link.get("channel_id", channel_id) == channel_id]
            if positions != [receivers[station]["station_ecef_m"]]:
                raise PlannerError("RECEIVER_STATION_MISMATCH", "Координаты приёмника и ground_link различаются")
    if set(receivers) != used:
        raise PlannerError("RECEIVER_ADMISSION_UNUSED", "Допуск содержит станции, не используемые бортом")
    return receivers, bindings


def apply_admissions(receivers, states, time_s):
    """Без допуска native не подтверждает чтение. Каждую станцию проверять по сумме каналов."""
    totals, active = {}, {}
    for channels in states.values():
        for row in channels:
            if row["status"] != "active":
                continue
            station = row["station_id"]
            if receivers is None or not any(a <= time_s < b for a, b in receivers[station]["intervals_s"]):
                row.update(status="unavailable", reason="receiver_not_admitted")
            else:
                totals[station] = totals.get(station, 0.0) + row["rate_bps"]
                active.setdefault(station, []).append(row)
    for station, rate in totals.items():
        capacity = receivers[station]["capacity_bps"]
        if rate > capacity and not math.isclose(rate, capacity, rel_tol=1e-12, abs_tol=0.0):
            for row in active[station]:
                row.update(status="unavailable", reason="receiver_capacity_exceeded")
            yield station, rate, capacity
