"""Применение допуска наземных станций к каналам бортового накопителя."""

import math
from copy import deepcopy

from mission_planner.domain.plans import schedule_hash
from mission_planner.errors import PlannerError
from mission_planner.plugins.twin.spacecraft.spacecraft_links import channel_bindings
from mission_planner.plugins.experiment.data_transport.reception import read_receiver_admission


class ReceiverAdmissions:
    """Разрешения на поток по одной версии программы аппарата; мощность не меняют."""

    def __init__(self, schedule, inputs):
        if not isinstance(inputs, dict):
            raise PlannerError("RECEIVER_ADMISSION_INVALID", "Нужен словарь station_id → допуск")
        self.receivers = {key: read_receiver_admission(value) for key, value in inputs.items()}
        used = set()
        identity = schedule_hash(schedule)
        for key, data in self.receivers.items():
            if key != data["station_id"]:
                raise PlannerError("RECEIVER_STATION_MISMATCH", "Имя входа должно совпадать с ID станции")
            if (
                data["sender_schedule_hash"] != identity
                or data["epoch_utc"] != schedule.scenario.epoch_utc
                or data["horizon_s"] != schedule.scenario.horizon_s
            ):
                raise PlannerError(
                    "RECEIVER_PLAN_MISMATCH", "Допуск выдан для другого расписания или часов аппарата"
                )
        for action in schedule.actions:
            if not action.kind.startswith("downlink"):
                continue
            for channel in channel_bindings(action, required=True, stations_required=True):
                station = channel["station_id"]
                used.add(station)
                if station not in self.receivers:
                    raise PlannerError(
                        "RECEIVER_ADMISSION_MISSING", "Нет допуска для станции", station_id=station
                    )
                links = [
                    row
                    for row in action.parameters["ground_links"]
                    if row.get("station_id") == station
                    and row.get("channel_id", channel["channel_id"]) == channel["channel_id"]
                ]
                if (
                    len(links) != 1
                    or links[0].get("station_ecef_m") != self.receivers[station]["station_ecef_m"]
                ):
                    raise PlannerError(
                        "RECEIVER_STATION_MISMATCH", "Координаты приёмника и ground_link различаются"
                    )
        if set(self.receivers) != used:
            raise PlannerError("RECEIVER_ADMISSION_UNUSED", "Допуск содержит станции, не используемые бортом")

    @property
    def edges(self):
        """Границы контактов обязательно входят в сетку ресурсного интегратора."""
        return {t for data in self.receivers.values() for row in data["intervals_s"] for t in row}

    def apply(self, states, time_s):
        """Закрыть неподтверждённые окна; превышение общей ёмкости не исправлять молча."""
        totals = {}
        for channels in states.values():
            for row in channels:
                data = self.receivers[row["station_id"]]
                if row["status"] != "active":
                    continue
                if not any(start <= time_s < end for start, end in data["intervals_s"]):
                    row.update(status="unavailable", reason="receiver_not_admitted")
                else:
                    key = row["station_id"]
                    totals[key] = totals.get(key, 0.0) + row["rate_bps"]
        exceeded = []
        for station, rate in totals.items():
            capacity = self.receivers[station]["capacity_bps"]
            if rate > capacity and not math.isclose(rate, capacity, rel_tol=1e-12, abs_tol=0.0):
                exceeded.append((station, rate, capacity))
                for channels in states.values():
                    for row in channels:
                        if row["station_id"] == station and row["status"] == "active":
                            row.update(status="unavailable", reason="receiver_capacity_exceeded")
        return exceeded

    def provenance(self):
        """Сохранить область действия и исходные свидетельства рядом с балансом."""
        return deepcopy(self.receivers)
