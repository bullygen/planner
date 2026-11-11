"""L3 antennaarray: состояние всех приводов на точной отсечке подтверждённого плана.

Поддерживает slew, settle, scan и последующее tracking. Это физическая часть
оперативного перепланирования; она не изменяет цели, прошлое и future segment.
"""

import math
from copy import deepcopy
from types import SimpleNamespace

from mission_planner.domain.plans import require_checked
from mission_planner.plugins.twin.antenna.antenna_execution import execution_checkpoint
from mission_planner.errors import PlannerError
from mission_planner.physics.antenna.antenna import advance_drive_state
from mission_planner.physics.antenna.antenna import initial_drive_state
from mission_planner.physics.antenna.antenna import transition_state
from mission_planner.physics.antenna.antenna_motion import AxisMotion
from mission_planner.physics.antenna.antenna_counters import completed_long_slew_count
from mission_planner.physics.astrometry.geometry import eop_values
from mission_planner.storage.local_project_store import digest


def antenna_state_at(schedule, at_s, *, trajectories=None):
    """Восстановить q/v и режим управления без повторного прогона всей миссии.

Нужна L3-трасса continuous-tracking-v3 с hash из независимого checker.
Старый rest-boundary результат требует перепроверки, а не скрытой миграции.
"""
    require_checked(schedule)
    scenario = schedule.scenario
    if (scenario.scenario != "antennaarray" or type(at_s) not in (int, float)
            or not math.isfinite(at_s) or not 0 <= at_s <= scenario.horizon_s):
        raise PlannerError("ANTENNA_STATE_TIME_INVALID", "Нужны antennaarray и SI-время внутри горизонта")
    if (schedule.diagnostics.get("check_level") != "dynamics"
            or schedule.diagnostics.get("antenna_trace_hash") != digest(schedule.state_trace)):
        raise PlannerError("EVENT_STATE_UNAVAILABLE", "Нужна неизменённая трасса физической проверки плана")
    return _state_at(schedule, at_s, directions=_directions(schedule.scenario,trajectories))


def forecast_state_reader(schedule, trace, *, trajectories=None):
    """L3 читает собственную рассчитанную трассу; hash вычисляется один раз.

Этот reader не объявляет исходный план проверенным и не создаёт checkpoint.
Публичный путь событий antenna_state_at сохраняет require_checked выше.
"""
    context = SimpleNamespace(scenario=schedule.scenario, state_trace=trace, checked_hash=None,
                              diagnostics={"antenna_trace_hash": digest(trace)})
    directions=_directions(schedule.scenario,trajectories)
    return lambda at_s: _state_at(context, at_s, directions=directions)


def _directions(scenario, trajectories):
    from mission_planner.physics.astrometry.moving_target import TrajectoryDirection
    eop=eop_values(scenario.config)
    return {(name,station['station_id']):TrajectoryDirection(trajectory,station,scenario.epoch_utc,eop)
            for name,trajectory in (trajectories or {}).items() for station in scenario.config['stations']}


def _state_at(schedule, at_s, *, directions=None):
    """Общая кинематика отсечки по исходным профилям, без изменения их длительности."""
    scenario = schedule.scenario
    if type(at_s) not in (int, float) or not math.isfinite(at_s) or not 0 <= at_s <= scenario.horizon_s:
        raise PlannerError("ANTENNA_STATE_TIME_INVALID", "Отсечка должна быть внутри горизонта")
    checkpoint = execution_checkpoint(scenario)
    if checkpoint and at_s < checkpoint["at_s"]:
        raise PlannerError("ANTENNA_STATE_TIME_INVALID", "Прошлое предыдущего события смотрите в родительской версии плана")
    if checkpoint and at_s < checkpoint["resume_s"]:
        states = {}
        for key, initial in checkpoint["snapshot"]["states"].items():
            state = {"ready_s": at_s, "time_s": at_s, "tracking_source_id": None, "active_scan_id": None,
                     "long_slew_count": initial.get("long_slew_count"),
                     "cumulative_slew_deg": initial["cumulative_slew_deg"], "phase": "idle"}
            for axis in ("az", "el"):
                record = checkpoint["stop_profiles"][key][axis]
                motion = AxisMotion(record["position_deg"], record["velocity_deg_s"], tuple(map(tuple, record["phases"])))
                elapsed = at_s - checkpoint["at_s"]
                sample = motion.state(min(elapsed, motion.duration_s))
                state[axis + "_deg"] = sample["position_deg"]
                state[axis + "_velocity_deg_s"] = sample["velocity_deg_s"] if elapsed < motion.duration_s else 0.
                state["cumulative_slew_deg"] += sample["path_deg"]
                if elapsed < motion.duration_s:
                    state["phase"] = "braking"
            states[key] = state
        return {"at_s": at_s, "parent_checked_hash": schedule.checked_hash,
                "parent_trace_hash": schedule.diagnostics["antenna_trace_hash"],
                "drive_model": "continuous-tracking-v3", "states": states, "states_hash": digest(states)}
    latest = {}
    for row in schedule.state_trace:
        if row.get("drive_model") != "continuous-tracking-v3":
            raise PlannerError("EVENT_STATE_UNAVAILABLE", "Перепроверьте план с непрерывной моделью приводов v3")
        key = row["station_id"]
        if row["slew_start_s"] <= at_s and (key not in latest or latest[key]["slew_start_s"] <= row["slew_start_s"]):
            latest[key] = row
    config, states = scenario.config, {}
    sources = {source["source_id"]: source for source in config["sources"]}
    directions=directions or {}
    sources.update({name:{'source_id':name} for name,_ in directions})
    eop = eop_values(config)
    for station in config["stations"]:
        key = station["station_id"]
        row = latest.get(key)
        if row is None:
            state = (dict(checkpoint["resume_states"][key]) if checkpoint else
                     initial_drive_state(station))
            for axis in ("az", "el"):
                state.setdefault(axis + "_velocity_deg_s", 0.)
            state = advance_drive_state(station, state, sources, scenario.epoch_utc, at_s, eop,
                                        direction_at=directions.get((state.get('tracking_source_id'),key)))
            state.update(phase="idle", time_s=at_s)
        else:
            elapsed = at_s - row["slew_start_s"]
            movement = deepcopy(row["movement"])
            # Используется конфигурация подтверждённого родителя, включая
            # прежние пределы привода при будущем slew_performance_change.
            axis = movement["axis_motion"]["az"]
            az_motion = AxisMotion(axis["position_deg"], axis["velocity_deg_s"], tuple(map(tuple, axis["phases"])))
            acquired_az = az_motion.state(az_motion.duration_s)["position_deg"]
            direction=directions.get((row['source_id'],key))
            if row.get('direction_identity') and (direction is None or direction.identity!=row['direction_identity']):
                raise PlannerError('TRACKING_DIRECTION_REQUIRED', 'Для чтения состояния нужен исходный вход направления')
            movement["tracking"] = {"station": station, "source": sources[row["source_id"]],
                                    "epoch": scenario.epoch_utc, "start_s": row["slew_start_s"],
                                    "eop": list(eop), "reference_az_deg": acquired_az,
                                    **({'requires_direction':True,'direction_identity':direction.identity} if direction is not None else {})}
            base_slew = row["entry_state"]["cumulative_slew_deg"]
            if elapsed < movement["duration_s"]:
                state = transition_state(movement, elapsed, direction_at=direction)
                state["cumulative_slew_deg"] += base_slew
                state.update(ready_s=at_s, time_s=at_s, command_source_id=row["source_id"],
                             tracking_source_id=row["source_id"] if elapsed >= movement["acquisition_s"] else None,
                             settle_remaining_s=movement["duration_s"] - elapsed if state["phase"] == "settle" else 0.)
            else:
                if at_s >= row["end_s"]:
                    base = {field: row[field] for field in ("az_deg", "el_deg", "az_velocity_deg_s", "el_velocity_deg_s")}
                    base["ready_s"] = row["end_s"]
                else:
                    base = transition_state(movement, movement["duration_s"], direction_at=direction)
                    base["ready_s"] = row["slew_start_s"] + movement["duration_s"]
                base["tracking_source_id"] = row["source_id"]
                state = advance_drive_state(station, base, sources, scenario.epoch_utc, at_s, eop,
                                            direction_at=direction)
                state.update(phase="tracking", time_s=at_s, cumulative_slew_deg=base_slew + movement["angular_path_deg"])
            state["long_slew_count"] = completed_long_slew_count(station, row["entry_state"], movement, elapsed_s=elapsed)
        state["active_scan_id"] = row["action_id"] if row and row["time_s"] <= at_s < row["end_s"] else None
        states[key] = state
    return {"at_s": at_s, "parent_checked_hash": schedule.checked_hash,
            "parent_trace_hash": schedule.diagnostics["antenna_trace_hash"],
            "drive_model": "continuous-tracking-v3", "states": states, "states_hash": digest(states)}
