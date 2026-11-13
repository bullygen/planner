"""L3 antennaarray: условия по существующей кинематике, без модели ресурсов КА."""

import math

from mission_planner.domain.routine_conditions import first_termination, has_runtime_conditions
from mission_planner.domain import Violation
from mission_planner.errors import PlannerError
from mission_planner.plugins.twin.antenna.antenna_state import forecast_state_reader
from mission_planner.plugins.twin.routine_monitor import before_cut
from mission_planner.plugins.twin.routine_monitor import termination_violation

STATE_UNITS = {"time_s": "s", "ready_s": "s", "cumulative_slew_deg": "deg", "long_slew_count": "1",
    "az_deg": "deg", "el_deg": "deg", "az_velocity_deg_s": "deg/s", "el_velocity_deg_s": "deg/s"}


def tracking_reader(scenario, action, initial_reader, *, trajectories=None):
    """Последовательные отсчёты одного scan: O(станций) памяти, без replay от начала."""
    from mission_planner.physics.antenna.antenna import advance_drive_state
    from mission_planner.physics.astrometry.geometry import eop_values
    stations = {s["station_id"]: s for s in scenario.config["stations"]}
    sources = {s["source_id"]: s for s in scenario.config["sources"]}
    from mission_planner.plugins.twin.antenna.antenna_state import _directions
    directions=_directions(scenario,trajectories)
    sources.update({name:{'source_id':name} for name,_ in directions})
    eop = eop_values(scenario.config)
    previous, states = None, None
    def read(at_s):
        nonlocal previous, states
        if previous is None or at_s < previous:
            initial = initial_reader(at_s)["states"]
            states = {key: dict(initial[key]) for key in action.resources}
        elif at_s > previous:
            states = {key: dict(advance_drive_state(stations[key], state, sources, scenario.epoch_utc, at_s, eop,
                              direction_at=directions.get((state.get('tracking_source_id'),key))), time_s=at_s)
                      for key, state in states.items()}
        previous = at_s
        return {"states": states}
    return read


def condition_samples(action, rule, entry_only, *, read_state, quantum):
    """Одинаковая сетка и поля для физического provider GDS и независимого L3."""
    expression = rule["expression"]
    source = expression.get("state_source", "clock")
    if source not in ("clock", "antenna_station"):
        raise PlannerError("ROUTINE_STATE_SOURCE_UNSUPPORTED", "Антенный twin не предоставляет этот источник состояния")
    selected = expression.get("state_selector", {}).get("station_id")
    stations = sorted(action.resources) if selected == "*" else [selected]
    if source == "antenna_station" and any(key not in action.resources for key in stations):
        raise PlannerError("ROUTINE_STATE_SOURCE_UNSUPPORTED", "Условие относится к станции вне действия")
    count = 1 if entry_only else math.ceil(action.duration_s / quantum)
    for index in range(count):
        at_s = action.start_s + index * quantum
        if at_s >= action.get_end_s():
            break
        if source == "clock":
            yield {"time_s": at_s, "values": {}, "units": {}}
        else:
            state = read_state(at_s)["states"]
            for key in stations:
                yield {"time_s": at_s, "values": state[key], "units": STATE_UNITS, "resource_id": key}


def monitor_antenna(schedule, violations, trace, states, executed, *, trajectories=None, assessment=None):
    """Отсечь прогноз на первой дискретной проверке; скорости не обнуляются."""
    if not has_runtime_conditions(schedule):
        return violations, trace, states, executed
    if violations:
        # Неподтверждённая исходная траектория не является свидетельством
        # выполнения условий. L4 не получает непроверенные процедуры.
        return [*violations, Violation(name="routine-unavailable", code="ROUTINE_FORECAST_UNAVAILABLE",
            message="Траектория не подтверждена; условия процедур не оценены")], trace, states, []
    read_state = forecast_state_reader(schedule, trace, trajectories=trajectories)
    quantum = schedule.scenario.time_quantum_s

    def samples(action, rule, entry_only):
        reader = tracking_reader(schedule.scenario, action, read_state, trajectories=trajectories)
        return condition_samples(action, rule, entry_only, read_state=reader, quantum=quantum)

    event = first_termination(schedule, samples, assessment=assessment)
    if event is None:
        return violations, trace, states, executed
    at_s = event["time_s"]
    snapshot = read_state(at_s)
    prefix = [row for row in trace if before_cut(row, at_s)]
    prefix.extend({"table": "routine_state", "station_id": key, "action_id": state.get("active_scan_id"),
                   **state, "time_s": at_s} for key, state in snapshot["states"].items())
    event["state_hash"] = snapshot["states_hash"]
    return [*violations, termination_violation(event)], prefix, snapshot["states"], [a for a in executed if a.get_end_s() <= at_s]
