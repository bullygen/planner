"""L1, только antennaarray: независимые критерии minimum-slew из физической L3.

Подключение — source=execution в objectives, без запуска дополнительной физики.
Время самого медленного привода и суммарный путь осей не складываются в балл.
Путь в градусах не является механической работой: модель моментов здесь отсутствует.
"""

from mission_planner.errors import PlannerError
from mission_planner.physics.units import convert_value


class MinimumSlew:
    """Компонент §4 антенного сценария, доступный также непосредственно из Python."""

    SCENARIOS = ("antennaarray",)
    METRIC_UNITS = {"max_network_slew_time_s": "s", "total_network_slew_time_s": "s",
                    "total_slew_path_deg": "deg"}

    def summarize(self, execution):
        """Свернуть готовую трассу за O(число записей), без копирования телеметрии.

        На каждый скан берётся max времени перенаведения участвующих станций;
        для плана доступны max и сумма этих сетевых времён. Путь — сумма
        интегралов |скорости| обеих осей, уже рассчитанных моделью движения.
        Начальные cumulative counters не входят в стоимость нового плана.
        Требуются все участвующие станции, без повторов и пропусков.
        """
        if execution.schedule.scenario.scenario not in self.SCENARIOS:
            raise PlannerError("ENGINE_SCENARIO_MISMATCH", "minimum-slew применяется только к antennaarray")
        if not execution.success:
            raise PlannerError("MINIMUM_SLEW_UNCONFIRMED", "Нельзя ранжировать неисполненный план как дешёвое перенаведение")
        scans = {}
        for action in execution.executed_actions:
            if action.kind != "science_scan":
                continue
            if action.name in scans or not action.resources or len(set(action.resources)) != len(action.resources):
                raise PlannerError("MINIMUM_SLEW_TRACE_INVALID", "Нужны уникальные сканы и участвующие станции")
            scans[action.name] = {"pending": set(action.resources), "duration_s": 0., "path_deg": 0.}
        for row in execution.telemetry:
            key = row.get("action_id")
            if key not in scans:
                continue
            scan = scans[key]
            station = row.get("station_id")
            if station not in scan["pending"]:
                raise PlannerError("MINIMUM_SLEW_TRACE_INVALID", "Повторная или посторонняя станция в трассе скана", action_id=key)
            values = {}
            for field, unit in (("slew_duration_s", "s"), ("slew_path_deg", "deg")):
                if field not in row:
                    raise PlannerError("MINIMUM_SLEW_TRACE_INVALID", "Нет физического времени/пути перенаведения", field=field)
                values[field] = convert_value(row[field], execution.telemetry_units.get(field), unit, field=field)
                if values[field] < 0:
                    raise PlannerError("MINIMUM_SLEW_TRACE_INVALID", "Время/путь не могут быть отрицательными", field=field)
            scan["pending"].remove(station)
            scan["duration_s"] = max(scan["duration_s"], values["slew_duration_s"])
            scan["path_deg"] += values["slew_path_deg"]
        if any(scan["pending"] for scan in scans.values()):
            raise PlannerError("MINIMUM_SLEW_TRACE_INVALID", "Трасса не содержит все участвующие станции")
        return {"metrics": {
                    "max_network_slew_time_s": max((s["duration_s"] for s in scans.values()), default=0.),
                    "total_network_slew_time_s": sum(s["duration_s"] for s in scans.values()),
                    "total_slew_path_deg": sum(s["path_deg"] for s in scans.values())},
                "metric_units": dict(self.METRIC_UNITS),
                "per_scan": [{"action_id": key, "network_slew_time_s": s["duration_s"], "slew_path_deg": s["path_deg"]}
                             for key, s in scans.items()]}
