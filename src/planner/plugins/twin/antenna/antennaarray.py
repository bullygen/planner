"""L3, только сценарий antennaarray: приводы станций и выполнение сетевых scans.

Не использует SOAP, АКБ КА, бортовые SSD и тепловую модель spacecraft/resources.
Состояние этого twin — az/el, готовность и суммарный поворот каждой антенны.
Clock/атмосферные ошибки измерений относятся к L4 science/antennaarray.py.
"""

from copy import copy, deepcopy
from typing import ClassVar

from planner.domain import DynamicConstraintFeedback, TwinRunResult, Violation
from planner.domain.plans import require_checked
from planner.errors import PlannerError
from planner.physics.antenna.antenna import (
    DRIVE_TIME_TOLERANCE_S,
    available,
    initial_drive_state,
    observing_available,
    receiver_beam_margin,
    track_until,
    transition,
    visibility,
)
from planner.physics.antenna.antenna_counters import completed_long_slew_count
from planner.physics.astrometry.geometry import eop_values, source_coordinates
from planner.plugins.twin.antenna.tracking.execution import completed_history_actions, execution_checkpoint
from planner.ports.execution.measurements import measured_engine_method
from planner.runtime.engines.implementation import engine_spec


AXIS_SAMPLE_UNITS = {'/axis_samples/*/az_rate_deg_s':'deg/s', '/axis_samples/*/el_rate_deg_s':'deg/s'}


def axis_rate_samples(movement, start, scan, at_end, *, direction_at=None):
    """Signed model velocities at az/el phase boundaries and at scan entry/exit."""
    from planner.physics.antenna.antenna import tracking_state, transition_state
    context = movement['tracking']
    times = {0.,movement['acquisition_s'],movement['duration_s']}
    for axis in ('az','el'):
        elapsed = 0.
        for duration,_ in movement['axis_motion'][axis]['phases']:
            elapsed += duration
            times.add(min(elapsed,movement['acquisition_s']))
    def sample(t,state):
        return {'time_s':t,'az_rate_deg_s':state['az_velocity_deg_s'],'el_rate_deg_s':state['el_velocity_deg_s']}
    samples = {start+t:sample(start+t,transition_state(movement,t,direction_at=direction_at)) for t in sorted(times)}
    entry = tracking_state(context['station'],context['source'],context['epoch'],scan.start_s,tuple(context['eop']),
                           reference_az_deg=context['reference_az_deg'],direction_at=direction_at)
    samples[scan.start_s] = sample(scan.start_s,entry)
    samples[scan.get_end_s()] = sample(scan.get_end_s(),at_end)
    return [samples[t] for t in sorted(samples)]


def antenna_trace(schedule, *, trajectories=None, condition_assessment=None, sample_axis_rates=False, station_transition=None) -> tuple[list, list, dict, list]:
    """Пересчитать причинную последовательность по всем станциям с исходного состояния.

Каждое scan проверяется на всём интервале. Отказ не выдаёт успешное измерение;
станция остаётся в последнем подтверждённом состоянии. Финальный L4 получает
только выполненные scans, включая явно разрешённый двухстанционный legacy.
"""
    scenario, config = schedule.scenario, schedule.scenario.config
    from planner.plugins.experiment.antenna.instruments import (
        check_instrument_interval,
        instrument_definitions,
    )
    instruments = instrument_definitions(scenario) if 'system_instruments' in config else None
    trajectories = trajectories or {}
    for source in config["sources"]:
        source_coordinates(source)
    sources = {s["source_id"]: s for s in config["sources"]}
    if set(sources) & set(trajectories):
        raise PlannerError('TARGET_INPUT_CONFLICT', 'Динамическая цель не должна заменять каталожную запись')
    for name in trajectories:
        sources[name] = {'source_id':name,'enabled':True}
    requested = {a.target_id for a in schedule.actions if a.kind=='receive'}
    if set(trajectories) != requested:
        raise PlannerError('TARGET_INPUT_REQUIRED', 'Нужна одна траектория для каждой цели приёма и только для неё')
    from planner.physics.astrometry.moving_target import TrajectoryDirection
    directions = {}
    stations = {s["station_id"]: s for s in config["stations"]}
    checkpoint = execution_checkpoint(scenario)
    states = (deepcopy(checkpoint["resume_states"]) if checkpoint else
              {key: initial_drive_state(value) for key, value in stations.items()})
    from planner.physics.antenna.antenna_network import minimum_stations
    minimum = minimum_stations(config)
    eop = eop_values(config)
    violations, trace, executed = [], [], []
    for action in sorted(schedule.actions, key=lambda a: (a.start_s, a.name)):
        if action.kind in ("slew", "idle", "settle"):
            continue  # Служебные бары материализуются из последовательности observations.
        if action.kind == 'science_scan':
            try:
                check_instrument_interval(scenario, action.parameters, action.resources, action.start_s, action.get_end_s(), definitions=instruments)
            except PlannerError as error:
                violations.append(Violation(name='instrument-' + action.name, code=error.code,
                    message=error.message, activity_ids=[action.name], time_range=[action.start_s, action.get_end_s()],
                    observed=error.details))
                continue
        source = sources.get(action.target_id)
        if source is None or not observing_available(source, action.start_s, action.get_end_s()):
            violations.append(Violation(name=f"missing-{action.name}", code="1300_SOURCE_UNAVAILABLE", message="Источник отсутствует или отключён", activity_ids=[action.name]))
            continue
        participants = action.resources
        required_count = 1 if action.kind=='receive' else minimum
        if (len(set(participants)) < required_count or any(key not in stations for key in participants)
                or action.kind=='receive' and len(participants)!=1):
            violations.append(Violation(name=f"count-{action.name}", code="1318_STATION_COUNT", message="Недостаточно станций для science scan", activity_ids=[action.name]))
            continue
        action_errors, pending, pending_trace = [], {}, []
        for key in participants:
            station, state = stations[key], states[key]
            try:
                options = {}
                if action.kind=='receive':
                    margin = receiver_beam_margin(station)
                    if margin < 0:
                        raise PlannerError('RECEIVER_BEAM_MISSED', 'Ошибка сопровождения превышает полуширину луча станции',
                                           station_id=key, receiver_beam_margin_deg=margin)
                    pair=(action.target_id,key)
                    if pair not in directions:
                        directions[pair]=TrajectoryDirection(trajectories[action.target_id],station,scenario.epoch_utc,eop)
                    options={'direction_at':directions[pair]}
                movement = (station_transition or transition)(station, state, source, scenario.epoch_utc, state["ready_s"], eop, **options)
                ready = state["ready_s"] + movement["duration_s"]
                if ready > action.start_s + DRIVE_TIME_TOLERANCE_S:
                    raise PlannerError("SLEW_TOO_LONG", "Перенаведение не завершается до скана", required_start_s=ready)
                if not available(station, state["ready_s"], action.get_end_s()):
                    raise PlannerError("STATION_UNAVAILABLE", "Станция недоступна на интервале")
                if not observing_available(station, action.start_s, action.get_end_s()):
                    raise PlannerError("STATION_OBSERVATION_UNAVAILABLE", "Наблюдения станции недоступны на интервале скана")
                view = visibility(source, station, scenario.epoch_utc, action.start_s, action.get_end_s(), eop,
                                  step_s=config.get("geometry_step_s", scenario.time_quantum_s), retain_samples=False,**options)
                if not view["visible"]:
                    raise PlannerError("VISIBILITY", "Источник ниже допустимого горизонта", margin=view["elevation_margin_deg"])
                # После наведения tracking сохраняется до конца скана, включая gap.
                tracked = track_until(station, source, scenario.epoch_utc, ready, action.get_end_s(), eop,
                                      reference_az_deg=movement["az_deg"],**options)
                pending[key] = {field: tracked[field] for field in ("az_deg", "el_deg", "az_velocity_deg_s", "el_velocity_deg_s")}
                pending[key].update({"tracking_source_id": action.target_id,
                                "ready_s": action.get_end_s(),
                                "long_slew_count": completed_long_slew_count(station, state, movement),
                                "cumulative_slew_deg": state["cumulative_slew_deg"] + movement["angular_path_deg"]})
                pending_trace.append({"action_id": action.name, "station_id": key, "time_s": action.start_s,
                              **({'direction_identity':directions[(action.target_id,key)].identity, 'receiver_beam_margin_deg':margin} if options else {}),
                              **({'axis_samples':axis_rate_samples(movement,state['ready_s'],action,tracked,**options)}
                                 if sample_axis_rates else {}),
                              "end_s": action.get_end_s(), "slew_start_s": state["ready_s"],
                              "slew_duration_s": movement["duration_s"],
                              "slew_path_deg": movement["angular_path_deg"],
                              "drive_model": "continuous-tracking-v3", "source_id": action.target_id,
                              "entry_state": deepcopy(state),
                              "movement": {field: deepcopy(movement[field]) for field in
                                           ("duration_s", "acquisition_s", "axis_motion", "angular_path_deg", "settle_s")},
                              **{field: tracked[field] for field in ("az_deg", "el_deg", "az_velocity_deg_s", "el_velocity_deg_s")},
                              "elevation_margin_deg": view["elevation_margin_deg"],
                              "long_slew_count": pending[key]["long_slew_count"],
                              "cumulative_slew_deg": pending[key]["cumulative_slew_deg"]})
            except PlannerError as error:
                action_errors.append(Violation(name=f"{action.name}-{key}", code=error.code, message=error.message,
                                               activity_ids=[action.name], time_range=[action.start_s, action.get_end_s()],
                                               observed=error.details, severity='unknown' if error.symbol == 'SYSTEM_RECEIVER_INVALID' else 'hard',
                                               causal_tags=[f"station:{key}"]))
        violations.extend(action_errors)
        if not action_errors:
            states.update(pending)
            trace.extend(pending_trace)
            executed.append(action.clone())
    from planner.plugins.twin.antenna.tracking.routines import monitor_antenna
    return monitor_antenna(schedule, violations, trace, states, executed, trajectories=trajectories,
                           assessment=condition_assessment)


class AntennaTwin:
    """Детерминированная кинематическая модель; научный шум генерируется L4."""

    SCENARIOS = ('antennaarray',)
    IMPLEMENTATION_PACKAGES = ('scipy', 'astropy', 'pyerfa')
    IMPLEMENTATION_FILES: ClassVar = {"configuration_units": 'antenna_units.py', "routine_monitor": 'tracking/routines.py',
                            'instruments': '../../experiment/antenna/instruments.py', 'recorder':'station_recording.py',
                            'instrument_measurement_contract': '../../../domain/simulation/science.py',
                            'event_time': '../../../physics/astrometry/time.py',
                            'moving_target': '../../../physics/astrometry/moving_target.py',
                            'source_trajectory': '../../../physics/spacecraft/trajectory.py',
                            'trajectory_format': '../../science/astrometry/trajectories.py',
                            "label_sources": 'antenna_label_sources.py', "label_contract": '../label_sources.py',
                            "routine_conditions": '../../../domain/simulation/routine_conditions.py', "state_reader": 'tracking/state.py',
                            "condition_feedback": '../routine_monitor.py', "drive_counters": '../../../physics/antenna/antenna_counters.py',
                            "antenna_geometry": '../../../physics/antenna/antenna.py', "horizon_mask": '../../../physics/antenna/antenna_horizon.py',
                            "execution_measurements": '../../../ports/execution/measurements.py',
                            "named_failures": 'antenna_failures.py', "execution_metrics": '../../outer/antenna/minimum_slew.py'}

    def failure_model(self):
        """Сценарные воздействия L3/L4 не определяются общим Monte Carlo циклом."""
        from planner.plugins.twin.antenna import antenna_failures
        return antenna_failures

    def configuration_unit(self, path, scenario):
        """Единицы входа объявляет механическая модель, независимо от настроек ансамбля."""
        from planner.domain.data.parameter_units import matched_unit
        from planner.plugins.twin.antenna.antenna_units import CONFIGURATION_UNITS
        return matched_unit(path, CONFIGURATION_UNITS)

    def exposure_actions(self, schedule):
        """Интервалы наблюдений для надёжности L3 без расчёта научных данных."""
        return [a.name for a in [*completed_history_actions(schedule.scenario), *schedule.actions]
                if a.kind == 'science_scan']

    def __init__(self):
        self.spec = engine_spec(type(self), "twin", "antenna", configuration_units=True, transition=True, stateful=False,
                                runtime_inputs=True,
                                state_trace_format='antenna-drive-1.0',
                                fault_models=['station_outage', 'station_degraded_slew', 'source_unavailable', 'weather_station_outage', 'maintenance_window'],
                                full_mechanical_flexibility=False, drive_model="continuous-tracking-v3",
                                routine_conditions=True, routine_abort="forecast_cut", routine_state_sources=["clock", "antenna_station"])
        self.trajectories = {}

    def with_inputs(self, inputs):
        """Связать именованные цели приёма с готовыми траекториями, без нового расчёта КА."""
        from planner.plugins.science.astrometry.trajectories import input_trajectory
        if (not isinstance(inputs,dict) or any(not isinstance(name,str) or not name for name in inputs)):
            raise PlannerError('TARGET_INPUT_INVALID', 'Нужен словарь ID целей и проверенных траекторий')
        result=copy(self)
        result.trajectories={name:input_trajectory(value) for name,value in inputs.items()}
        return result

    def station_transition(self, station, state, source, epoch_utc, start_s, eop, **options):
        """Integrate the selected station's drive to acquisition and settling."""
        return transition(station, state, source, epoch_utc, start_s, eop, **options)

    def drive_trace(self, schedule, *, condition_assessment=None):
        """Execute this instance's drive model for the supplied station programme."""
        return antenna_trace(schedule, trajectories=self.trajectories, condition_assessment=condition_assessment,
                             station_transition=self.station_transition,
                             sample_axis_rates=schedule.scenario.config.get('sample_axis_rates',False))

    @measured_engine_method('l3_simulator_calls')
    def simulate_nominal(self, schedule, seed=42):
        """Исполнить проверенное расписание и передать конкретные причины отказов L2."""
        require_checked(schedule)
        assessment = {}
        errors, trace, states, executed = self.drive_trace(schedule,condition_assessment=assessment)
        if schedule.blocks:
            from planner.domain.hierarchy import block_trace_violations
            from planner.physics.telemetry.telemetry_samples import antenna_state_samples
            errors.extend(block_trace_violations(schedule, antenna_state_samples(schedule.scenario, trace)))
            rejected = {action for error in errors for action in error.activity_ids}
            executed = [a for a in executed if a.name not in rejected]
        checkpoint = execution_checkpoint(schedule.scenario)
        if checkpoint:
            executed = [*completed_history_actions(schedule.scenario), *executed]
            trace = [*deepcopy(checkpoint["history"]["telemetry"]), *trace]
        from planner.plugins.twin.antenna.station_recording import record
        receipts, failures = record(schedule.scenario, executed)
        if failures:
            errors.extend(failures)
            affected = {a for v in failures for a in v.activity_ids}
            executed = [a for a in executed if a.name not in affected]
        result = TwinRunResult(name=f"twin-{schedule.name}", schedule=schedule.clone(), success=not errors,
                             executed_actions=executed, final_state=deepcopy(states), telemetry=trace,
                             telemetry_units={**AXIS_SAMPLE_UNITS,"time_s": "s", "end_s": "s", "slew_start_s": "s", "slew_duration_s": "s",
                                              "az_deg": "deg", "el_deg": "deg", "elevation_margin_deg": "deg", "receiver_beam_margin_deg": "deg",
                                              "cumulative_slew_deg": "deg", "long_slew_count": "1", "slew_path_deg": "deg", "az_velocity_deg_s": "deg/s",
                                              "el_velocity_deg_s": "deg/s"},
                             feedback=DynamicConstraintFeedback(name="feedback", violations=errors, resource_profiles=trace),
                             provenance={"engine": self.spec.clone(), "seed": seed,
                                **({'target_trajectories':{key:{'identity':trajectory.identity,
                                    'provenance':deepcopy(trajectory.provenance),'interval_s':list(trajectory.interval_s)}
                                    for key,trajectory in self.trajectories.items()}}
                                   if self.trajectories else {})},
                             applicability=["Кинематика твёрдых осей; settle задан входными измерениями",
                                            "Упругие деформации и servo tracking error не моделируются"])
        from planner.plugins.outer.antenna.minimum_slew import MinimumSlew
        if assessment:
            result.provenance['condition_assessment'] = assessment
        if self.trajectories:
            result.applicability = [*result.applicability,
                'Для receive подтверждаются геометрическое наведение и кинематическое сопровождение',
                'Направления рассчитаны по одновременным положениям; световое время и рефракция не включены',
                'Принятый объём, RF-бюджет и научные задержки этим результатом не оцениваются']
        result.metric_units = dict(MinimumSlew.METRIC_UNITS)
        result.metrics = (MinimumSlew().summarize(result)['metrics'] if result.success else
                          {key: None for key in result.metric_units})
        from planner.plugins.twin.antenna.antenna_label_sources import sources
        result.provenance['label_sources'] = sources(result)
        if receipts:
            result.provenance['local_recordings'] = receipts
        return result
