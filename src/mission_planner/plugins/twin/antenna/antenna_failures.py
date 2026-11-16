"""Antennaarray, L3/L4: именованные отказы из §11 сценария.

Это преобразование явно заданных входов существующих моделей, без эвристик
шума от полосы, прогноза погоды или выдуманной модели доставки данных.
Изменения задают реализацию фиксированного плана; operational stop_and_replan
остаётся отдельной операцией в plugins/scheduler/antenna/antenna_events.py.
"""

import math
from copy import deepcopy

from mission_planner.errors import PlannerError
from mission_planner.plugins.scheduler.antenna.antenna_events import antenna_event_offset

SCHEMA = 'antennaarray-failure-models-1.0'
TWIN_FAILURES = ('station_outage', 'station_degraded_slew', 'source_unavailable',
                 'weather_station_outage', 'maintenance_window')
OBSERVATION_FAILURES = ('scan_failure', 'rfi_degradation', 'clock_degradation', 'atmosphere_bad')


def failure_catalogue():
    """Независимый JSON реестр; transport остаётся явно немоделируемым."""
    return {'schema': SCHEMA, 'scenario': 'antennaarray', 'models': [
        {'type': kind, 'layer': layer, 'status': 'supported'}
        for layer, kinds in [('L3', TWIN_FAILURES), ('L4', OBSERVATION_FAILURES)] for kind in kinds
    ] + [{'type': 'data_link_outage', 'layer': 'L4', 'status': 'not_modeled',
          'reason': 'Встроенная модель не содержит транспорт и коррелятор'}]}


def _ids(value, known=None):
    """Непустой список уникальных ID; разрешение scan/goal откладывается до плана."""
    if (not isinstance(value, list) or not value or any(not isinstance(k, str) or not k for k in value)
            or len(set(value)) != len(value) or (known is not None and set(value)-set(known))):
        raise PlannerError('ANTENNA_FAULT_INVALID', 'Укажите непустой список уникальных существующих ID')
    return value


def _value(value, *, positive=False):
    """Параметр уже в именованных физических единицах соответствующей модели."""
    if type(value) not in (int, float) or not math.isfinite(value) or (value <= 0 if positive else value < 0):
        raise PlannerError('ANTENNA_FAULT_INVALID', 'Нужен конечный неотрицательный физический параметр (строго положительный для этого предела)')
    return value


def compile_failures(scenario, failures, *, schedule=None, registry=None):
    """Проверить весь набор до вычислений; вернуть малые операции над owned clone.

Операции append допускают несколько интервалов недоступности одной станции.
Присваивания интенсивностей относятся ко всему прогнозу; time-local смену
привода выполняет отдельная операция события со снимком состояния.
"""
    if not isinstance(failures, list):
        raise PlannerError('ANTENNA_FAULT_INVALID', 'failures должен быть списком')
    if not failures:
        return []
    if scenario.scenario != 'antennaarray':
        raise PlannerError('ENGINE_SCENARIO_MISMATCH', 'Именованные антенные отказы не применяются к этому сценарию')
    config = scenario.config
    stations = {s['station_id']: (i, s) for i, s in enumerate(config['stations'])}
    sources = {s['source_id']: (i, s) for i, s in enumerate(config['sources'])}
    operations = []
    for failure in failures:
        if not isinstance(failure, dict) or not isinstance(failure.get('type'), str):
            raise PlannerError('ANTENNA_FAULT_INVALID', 'Каждый отказ требует type и параметры своего контракта')
        kind = failure['type']
        if kind == 'data_link_outage':
            raise PlannerError('FAULT_MODEL_NOT_AVAILABLE', 'data_link_outage требует отдельной модели транспорта; встроенный статус not_modeled')
        if kind not in TWIN_FAILURES + OBSERVATION_FAILURES:
            raise PlannerError('ANTENNA_FAULT_INVALID', 'Неизвестный тип антенного отказа', type=kind)
        if registry is not None:
            family = 'twin' if kind in TWIN_FAILURES else 'observation'
            engine = registry.resolve(family, scenario)
            if kind not in engine.spec.capabilities.get('fault_models', []):
                raise PlannerError('ENGINE_CAPABILITY_MISSING', 'Выбранная модель не объявляет обработку этого отказа', family=family, type=kind)
            if kind == 'scan_failure' and not engine.spec.capabilities.get('scan_observation_masks'):
                raise PlannerError('ENGINE_CAPABILITY_MISSING', 'scan_failure требует контракт usable scan IDs генератора наблюдений')
        if kind in ('station_outage', 'weather_station_outage', 'maintenance_window', 'source_unavailable'):
            id_field, records, collection = ('source_ids', sources, 'sources') if kind == 'source_unavailable' else ('station_ids', stations, 'stations')
            allowed = {'type', id_field, 'at_utc', 'end_utc'}
            selected = _ids(failure.get(id_field), records)
            begin = antenna_event_offset(scenario, failure.get('at_utc'))
            end = antenna_event_offset(scenario, failure.get('end_utc'))
            if not config.get('past_until_s', 0.) <= begin < scenario.horizon_s or end <= begin:
                raise PlannerError('ANTENNA_FAULT_INVALID', 'Интервал должен начинаться в будущей части горизонта и иметь положительную длину')
            for key in selected:
                operations.append(('append', [collection, records[key][0], 'observation_unavailable'], [begin, end]))
        elif kind == 'scan_failure':
            allowed = {'type', 'scan_ids', 'goal_ids'}
            selectors = [key for key in ('scan_ids', 'goal_ids') if key in failure]
            if len(selectors) != 1:
                raise PlannerError('ANTENNA_FAULT_INVALID', 'scan_failure требует ровно scan_ids или goal_ids')
            selector = selectors[0]
            selected = _ids(failure[selector])
            if schedule is not None:
                scans = [a for a in schedule.actions if a.kind == 'science_scan']
                known = {a.name if selector == 'scan_ids' else a.goal_id for a in scans}
                _ids(selected, known)
                for action in scans:
                    if (action.name if selector == 'scan_ids' else action.goal_id) in selected:
                        if action.start_s < config.get('past_until_s', 0.):
                            raise PlannerError('ANTENNA_FAULT_INVALID', 'scan_failure не изменяет зафиксированное прошлое')
                        operations.append(('append', ['science', 'failed_scans'], {'scan_id': action.name, 'reason': kind}))
        elif kind == 'rfi_degradation':
            allowed = {'type', 'delay_sigma_ps'}
            value = _value(failure.get('delay_sigma_ps'), positive=True)
            if value < config['science']['delay_sigma_ps']:
                raise PlannerError('ANTENNA_FAULT_INVALID', 'rfi_degradation не должен уменьшать заданный шум задержки')
            operations.append(('set', ['science', 'delay_sigma_ps'], value))
        else:
            key = failure.get('station_id')
            if not isinstance(key, str) or key not in stations:
                raise PlannerError('ANTENNA_FAULT_INVALID', 'Нужен существующий station_id')
            index, station = stations[key]
            if kind == 'station_degraded_slew':
                fields = {'max_az_speed_deg_s', 'max_el_speed_deg_s', 'az_acceleration_deg_s2', 'el_acceleration_deg_s2'}
                prefix, original, positive, direction = ['stations', index], station, True, 'decrease'
            elif kind == 'clock_degradation':
                fields = {'random_walk_s2_per_s', 'integrated_walk_s2_per_s3'}
                prefix, original, positive, direction = ['stations', index, 'clock_noise'], station['clock_noise'], False, 'increase'
            else:
                fields = {'cn_m_minus_one_third'}
                prefix, original, positive, direction = ['stations', index, 'wet_turbulence'], station['wet_turbulence'], False, 'increase'
            allowed = {'type', 'station_id'} | fields
            changed = fields & failure.keys()
            if not changed:
                raise PlannerError('ANTENNA_FAULT_INVALID', 'Не заданы изменяемые параметры отказа')
            for field in sorted(changed):
                value = _value(failure[field], positive=positive)
                if (direction == 'decrease' and value > original[field]) or (direction == 'increase' and value < original[field]):
                    raise PlannerError('ANTENNA_FAULT_INVALID', 'Указанное изменение улучшает параметр вместо объявленной деградации', field=field)
                operations.append(('set', [*prefix, field], value))
        if set(failure) - allowed:
            raise PlannerError('ANTENNA_FAULT_INVALID', 'Неизвестные поля именованного отказа', fields=sorted(set(failure)-allowed))
    # Несколько задающих один параметр отказов не имеют скрытого last-write-wins.
    assignments = [tuple(path) for operation, path, value in operations if operation == 'set']
    if len(assignments) != len(set(assignments)):
        raise PlannerError('ANTENNA_FAULT_INVALID', 'Один параметр назначен несколькими именованными отказами')
    return operations


def apply_failures(schedule, failures):
    """Применить проверенные операции только к переданной собственной копии плана."""
    operations = compile_failures(schedule.scenario, failures, schedule=schedule)
    for operation, path, value in operations:
        target = schedule.scenario.config
        for key in path[:-1]:
            target = target[key]
        if operation == 'append':
            target.setdefault(path[-1], []).append(deepcopy(value))
        else:
            target[path[-1]] = deepcopy(value)


def validate_named_failures(scenario, registry, configuration, *, schedule=None):
    """Проверить named models и запретить их незаметную отмену raw/случайным входом."""
    for stratum in configuration.get('fault_strata', []):
        operations = compile_failures(scenario, stratum.get('failures', []), schedule=schedule, registry=registry)
        raw_paths = [tuple(change['path']) for change in stratum.get('changes', [])]
        raw_paths += [tuple(parameter['path']) for parameter in configuration.get('parameters', [])]
        for operation, path, value in operations:
            named = tuple(path)
            if any(named[:len(raw)] == raw or raw[:len(named)] == named for raw in raw_paths):
                raise PlannerError('FAULT_PARAMETER_CONFLICT', 'Именованный отказ и changes/parameters изменяют один вход', path=path)
