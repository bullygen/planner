"""L2 callbacks только antennaarray: кинематика станций, без ресурсов КА/SOAP.

GDS state каждой станции содержит q/v, время состояния и индекс отслеживаемого
источника. Это позволяет продолжить tracking в gap, включая локальное окно.
"""

import math
from types import SimpleNamespace

import gds

from planner.errors import PlannerError
from planner.physics.antenna.antenna import (
    advance_drive_state,
    available,
    initial_drive_state,
    observing_available,
    track_until,
    visibility,
)
from planner.physics.antenna.antenna_counters import completed_long_slew_count, count_to_gds, long_slew_count
from planner.physics.antenna.antenna_motion import DRIVE_STATE_FIELDS, drive_state_vector
from planner.physics.astrometry.geometry import eop_values
from planner.plugins.scheduler.optimization.statistics import count_gds

GDS_STATE_WIDTH = len(DRIVE_STATE_FIELDS) + 4


def scheduler_state_vector(stations, sources, states=None, *, physical=False):
    """GDS v5: q/v, время, источник, путь, число длинных движений и physical.

Нулевой флаг оставляет динамические условия открытыми при построении domains.
После transition флаг единичный; cache GDS различает два контекста.
"""
    source_ids = sorted(sources)
    result = []
    for station in stations:
        state = states[station["station_id"]] if states is not None else initial_drive_state(station)
        source = state.get("tracking_source_id")
        result.extend([*drive_state_vector(state), state.get("ready_s", 0.),
                       source_ids.index(source) if source is not None else -1., state.get("cumulative_slew_deg", 0.),
                       count_to_gds(long_slew_count(station, state))])
    return [*result, float(physical)]


def install_callbacks(problem, scenario, goals, sources, stations, *, origin_s=0., operation_wrapper=None, visibility_trace=None, callback_report=None, twin=None):
    """Зарегистрировать физические providers наземной сети в общей задаче GDS."""
    if twin is None:
        from planner.plugins.twin.antenna.antennaarray import AntennaTwin
        twin = AntennaTwin()
    config, quantum = scenario.config, scenario.time_quantum_s
    from planner.plugins.experiment.antenna.instruments import (
        check_instrument_interval,
        instrument_definitions,
    )
    instruments = instrument_definitions(scenario) if 'system_instruments' in config else None
    eop, source_ids = eop_values(config), sorted(sources)
    counters = {"operation_provider_calls": 0, "transition_provider_calls": 0}

    def unpack(vector):
        if len(vector) != GDS_STATE_WIDTH * len(stations) + 1 or vector[-1] not in (0., 1.):
            raise PlannerError("ANTENNA_STATE_SCHEMA", "Нужен GDS state v5: q/v, время, источник, путь, счётчик и physical")
        states = {}
        for index, station in enumerate(stations):
            offset = GDS_STATE_WIDTH * index
            state = dict(zip(DRIVE_STATE_FIELDS, vector[offset:offset + len(DRIVE_STATE_FIELDS)], strict=True))
            state["ready_s"] = vector[offset + len(DRIVE_STATE_FIELDS)]
            source_index = vector[offset + len(DRIVE_STATE_FIELDS) + 1]
            if source_index != int(source_index) or not -1 <= source_index < len(source_ids):
                raise PlannerError("ANTENNA_STATE_SCHEMA", "Некорректный индекс источника в GDS state")
            state["tracking_source_id"] = source_ids[int(source_index)] if source_index >= 0 else None
            state["cumulative_slew_deg"] = vector[offset + len(DRIVE_STATE_FIELDS) + 2]
            count = vector[offset + len(DRIVE_STATE_FIELDS) + 3]
            if not math.isfinite(count) or count != int(count) or count < -1:
                raise PlannerError("ANTENNA_STATE_SCHEMA", "Некорректный счётчик длинных перенаведений GDS")
            state["long_slew_count"] = None if count == -1 else int(count)
            long_slew_count(station, state)
            states[station["station_id"]] = state
        return states

    def operation_duration(request):
        """Проверка scan и непрерывное продолжение q/v участвующих станций."""
        counters["operation_provider_calls"] += 1
        count_gds(operation_provider_calls=1)
        answer = gds.DurationResult()
        goal, states = goals[request.after], unpack(list(request.state))
        entry_states = {key: dict(value) for key, value in states.items()}
        answer.seconds, answer.status = goal.duration_s, gds.DurationStatus.FEASIBLE
        start, end = origin_s + request.start_seconds, origin_s + request.start_seconds + goal.duration_s
        # Compilation asks about the whole horizon before applying action.windows.
        # Reject only clearly outside intervals before costly astrometry/tracking.
        # A few ULPs make this an over-approximation; exact compiled windows and
        # the final checker remain authoritative, including their boundary rules.
        windows = getattr(goal, 'windows', ())
        if windows and not any(
                window.start_s - 4 * math.ulp(max(1., abs(start), abs(window.start_s))) <= start
                and end <= window.end_s + 4 * math.ulp(max(1., abs(end), abs(window.end_s)))
                for window in windows):
            answer.status = gds.DurationStatus.INFEASIBLE
            return answer
        source = sources[goal.target_id]
        try:
            if goal.kind == 'science_scan':
                check_instrument_interval(scenario, goal.parameters, goal.resources, start, end, definitions=instruments)
            if not observing_available(source, start, end):
                raise PlannerError("SOURCE_UNAVAILABLE", "Наблюдение источника запрещено на этом интервале")
            for station in stations:
                key = station["station_id"]
                if key not in goal.resources:
                    continue
                if not available(station, start, end) or not observing_available(station, start, end):
                    raise PlannerError("STATION_OBSERVATION_UNAVAILABLE", "Наблюдения станции недоступны")
                view = visibility(source, station, scenario.epoch_utc, start, end, eop,
                                  step_s=config.get("geometry_step_s", quantum), retain_samples=False)
                margin = view.get('elevation_margin_deg')
                if visibility_trace is not None and margin is not None:
                    visibility_trace.observe('elevation_margin_deg', key, goal.name, request.start_seconds / quantum, margin)
                if not view["visible"]:
                    raise PlannerError("VISIBILITY", "Источник ниже допустимого горизонта")
                # GDS вызывает provider также с initial_state для построения
                # domains. Тогда acquisition ещё отсутствует: проверяем сам scan.
                previous = states[key]
                tracking_begin = previous["ready_s"] if previous.get("tracking_source_id") == goal.target_id else start
                tracked = track_until(station, source, scenario.epoch_utc, tracking_begin, end, eop,
                                      reference_az_deg=previous["az_deg"])
                states[key] = {field: tracked[field] for field in DRIVE_STATE_FIELDS}
                states[key].update(ready_s=end, tracking_source_id=goal.target_id,
                                   long_slew_count=previous["long_slew_count"],
                                   cumulative_slew_deg=previous["cumulative_slew_deg"])
            if request.state[-1] == 1.:
                from planner.domain import Action
                from planner.domain.routine_conditions import first_termination, has_runtime_conditions
                from planner.plugins.twin.antenna.antenna_routines import condition_samples, tracking_reader
                context = SimpleNamespace(scenario=scenario, goals=SimpleNamespace(get_items=lambda: [goal]))
                if has_runtime_conditions(context):
                    action = Action(name=goal.name, goal_id=goal.name, kind=goal.kind, target_id=goal.target_id,
                                    start_s=start, duration_s=goal.duration_s, resources=goal.resources, parameters=goal.parameters)
                    context.actions = [action]
                    def read_state(at_s):
                        values = {}
                        for station in stations:
                            key = station["station_id"]
                            if key not in goal.resources:
                                continue
                            previous = entry_states[key]
                            begin = previous["ready_s"] if previous.get("tracking_source_id") == goal.target_id else start
                            tracked = track_until(station, source, scenario.epoch_utc, begin, at_s, eop,
                                                  reference_az_deg=previous["az_deg"])
                            values[key] = dict(tracked, ready_s=at_s, time_s=at_s,
                                               long_slew_count=previous["long_slew_count"],
                                               cumulative_slew_deg=previous["cumulative_slew_deg"], tracking_source_id=goal.target_id)
                        return {"states": values}
                    reader = tracking_reader(scenario, action, read_state)
                    event = first_termination(context, lambda a, r, entry: condition_samples(
                        a, r, entry, read_state=reader, quantum=quantum))
                    if event is not None:
                        raise PlannerError("ROUTINE_ABORT" if event["phase"] == "abort" else "ROUTINE_PRECONDITION",
                                           "Условие процедуры завершает прогноз", **event)
        except PlannerError as error:
            answer.status, answer.diagnostic = gds.DurationStatus.INFEASIBLE, str(error)
        answer.end_state, answer.certificate = scheduler_state_vector(stations, sources, states, physical=True), "antenna-scan-conditions-v5"
        return answer

    def transition_duration(request):
        """Network ready определяется самым медленным приводом; v остаётся непрерывной."""
        counters["transition_provider_calls"] += 1
        count_gds(transition_provider_calls=1)
        answer = gds.DurationResult()
        answer.status, answer.seconds = gds.DurationStatus.FEASIBLE, 0.
        states, goal = unpack(list(request.state)), goals[request.after]
        start = origin_s + request.start_seconds
        try:
            for station in stations:
                key = station["station_id"]
                if key not in goal.resources:
                    continue
                entry = advance_drive_state(station, states[key], sources, scenario.epoch_utc, start, eop)
                movement = twin.station_transition(station, entry, sources[goal.target_id], scenario.epoch_utc, start, eop)
                if not available(station, start, start + movement["duration_s"]):
                    raise PlannerError("STATION_UNAVAILABLE", "Станция недоступна при переходе")
                answer.seconds = max(answer.seconds, movement["duration_s"])
                states[key] = {field: movement[field] for field in DRIVE_STATE_FIELDS}
                states[key].update(ready_s=start + movement["duration_s"], tracking_source_id=goal.target_id,
                                   long_slew_count=completed_long_slew_count(station, entry, movement),
                                   cumulative_slew_deg=entry.get("cumulative_slew_deg", 0.) + movement["angular_path_deg"])
        except PlannerError as error:
            answer.status, answer.diagnostic = gds.DurationStatus.INFEASIBLE, str(error)
        answer.end_state, answer.certificate = scheduler_state_vector(stations, sources, states, physical=True), "antenna-synchronized-tracking-v5"
        return answer

    operation = operation_wrapper(operation_duration) if operation_wrapper else operation_duration
    problem.set_duration_provider(operation, "antenna-scan-v5")
    problem.set_transition_provider(transition_duration, "antenna-transition-v5", True)
    if callback_report is not None and operation_wrapper is None:
        callback_report['greedy_providers'] = (
            scheduler_state_vector(stations, sources), transition_duration, operation_duration)
    return counters
