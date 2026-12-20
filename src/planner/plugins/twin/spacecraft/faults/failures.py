"""L3/L4 spacecraft/svlbi: подключаемый реестр именованных отказов.

Энергетические воздействия меняют исходный вход, аппаратные события имеют
явный момент и мощность, научные маски сохраняют физические команды. Значения
и вероятности задаёт проект; отсутствие модели не заменяется эвристикой.
"""

from copy import deepcopy
from itertools import pairwise

from planner.errors import PlannerError
from planner.plugins.science.spacecraft.coverage.masks import KINDS as DATA_FAULTS
from planner.plugins.science.spacecraft.coverage.masks import compile_events
from planner.plugins.twin.spacecraft.equipment.hardware import (
    KINDS as HARDWARE_FAULTS, hardware_timeline, fault_profile, piecewise_value,
)
from planner.plugins.twin.spacecraft.radio.links import STATION_FAULT
from planner.plugins.twin.spacecraft.radio.links import compile_station_events
from planner.physics.spacecraft.propulsion import DUMP_FAILURE_KIND as DUMP_FAULT, compile_events as compile_dumps
from planner.plugins.twin.spacecraft.faults.parameter_failures import KIND as PARAMETER_FAULT
from planner.plugins.twin.spacecraft.faults.parameter_failures import sampling_override
from planner.ports.schema import finite_number

SCHEMA = 'spacecraft-failure-models-1.0'
SUPPORTED = ('solar_generation_low', 'battery_capacity_degraded', *DATA_FAULTS, *HARDWARE_FAULTS, STATION_FAULT, DUMP_FAULT, PARAMETER_FAULT)
PENDING = {
    'reaction_wheel_degradation': 'Задано заклинивание выбранного ротора с передачей момента корпусу; native модель события и перераспределение управления ещё не реализованы',
    'wheel_momentum_growth_high': 'Нужно явно задать физический источник дополнительного момента',
    'pointing_margin_degraded': 'Нужен явный возмущающий вход динамики или измерения ориентации',
    'VIRK_slew_slower_than_expected': 'Динамика привода ВИРК-М не подтверждена',
}


def failure_catalogue():
    """Реестр отделяет проверенные входы от ещё не реализованных механизмов."""
    return {'schema': SCHEMA, 'scenarios': ['spacecraft', 'svlbi'], 'models': [
        {'type': kind, 'layer': 'L4' if kind in DATA_FAULTS else 'L3/L4' if kind in HARDWARE_FAULTS or kind == STATION_FAULT else 'L3', 'status': 'supported',
         'scope': 'observation_data_mask' if kind in DATA_FAULTS else
                  'timed_hardware_state' if kind in HARDWARE_FAULTS else 'ground_station_availability' if kind == STATION_FAULT else
                  'project_stabilization_requirement' if kind == DUMP_FAULT else
                  'conditional_physical_parameter_distribution' if kind == PARAMETER_FAULT else 'forecast_initial_configuration'}
        for kind in SUPPORTED] + [
        {'type': kind, 'layer': 'L3/L4', 'status': 'not_modeled', 'reason': reason}
        for kind, reason in PENDING.items()]}


def _number(value, field):
    """Инженерное число, без bool, NaN, inf и скрытых преобразований единиц."""
    if not finite_number(value) or value < 0:
        raise PlannerError('SPACECRAFT_FAULT_INVALID', 'Нужен конечный неотрицательный параметр', field=field)
    return value


def compile_failures(scenario, failures, *, schedule=None, registry=None):
    """Проверить физические значения и вернуть присваивания существующих полей."""
    if not isinstance(failures, list):
        raise PlannerError('SPACECRAFT_FAULT_INVALID', 'failures должен быть списком')
    if not failures:
        return []
    if scenario.scenario not in ('spacecraft', 'svlbi'):
        raise PlannerError('ENGINE_SCENARIO_MISMATCH', 'Модель энергетики КА не относится к этому сценарию')
    sampling_override(scenario, {'failures': failures})
    resources = scenario.config.get('resources', {})
    operations, data_events, hardware_events, station_events, dump_events = [], [], [], [], []
    for fault in failures:
        if not isinstance(fault, dict) or not isinstance(fault.get('type'), str):
            raise PlannerError('SPACECRAFT_FAULT_INVALID', 'Именованный отказ требует type')
        kind = fault['type']
        if kind in PENDING:
            raise PlannerError('FAULT_MODEL_NOT_AVAILABLE', PENDING[kind], type=kind)
        if kind not in SUPPORTED:
            raise PlannerError('SPACECRAFT_FAULT_INVALID', 'Неизвестный тип отказа КА', type=kind)
        if registry is not None and kind not in registry.resolve('twin', scenario).spec.capabilities.get('fault_models', []):
            raise PlannerError('ENGINE_CAPABILITY_MISSING', 'Выбранный twin не объявил модель отказа', type=kind)
        if kind == PARAMETER_FAULT:
            # Это распределение, не присваивание среднего вместо реализации.
            # Общий sampler переведёт единицы и выдаст конкретные changes.
            continue
        if kind in DATA_FAULTS:
            if (registry is not None and scenario.profile.observation
                    and kind not in registry.resolve('observation', scenario).spec.capabilities.get('fault_models', [])):
                raise PlannerError('ENGINE_CAPABILITY_MISSING', 'Выбранный L4 не поддерживает эту маску данных', type=kind)
            data_events.extend(compile_events(scenario, [fault], schedule=schedule))
            continue
        if kind in HARDWARE_FAULTS:
            if (registry is not None and scenario.profile.observation
                    and not registry.resolve('observation', scenario).spec.capabilities.get('hardware_data_masks')):
                raise PlannerError('ENGINE_CAPABILITY_MISSING', 'L4 должен поддерживать маски данных аппаратных отказов')
            hardware_events.append(fault)
            continue
        if kind == STATION_FAULT:
            if registry is not None and kind not in registry.resolve('observation', scenario).spec.capabilities.get('fault_models', []):
                raise PlannerError('ENGINE_CAPABILITY_MISSING', 'Выбранный L4 не поддерживает недоступность наземной станции')
            station_events.append(fault)
            continue
        if kind == DUMP_FAULT:
            dump_events.append(fault)
            continue
        if scenario.config.get('past_until_s', 0.) > 0:
            raise PlannerError('SPACECRAFT_FAULT_INVALID', 'Изменение исходного состояния не переписывает зафиксированное прошлое; нужен новый прогноз события')
        if kind == 'solar_generation_low':
            if ('solar_array' in resources) == ('solar_generation_w' in resources):
                raise PlannerError('SOLAR_INPUT_INVALID', 'Нужен ровно один источник выработки СБ')
            if 'solar_array' in resources:
                if set(fault) != {'type', 'degradation_fraction'}:
                    raise PlannerError('SPACECRAFT_FAULT_INVALID', 'Для модели панелей задайте degradation_fraction')
                value = _number(fault['degradation_fraction'], 'degradation_fraction')
                original = resources['solar_array']['degradation_fraction']
                if not original <= value <= 1:
                    raise PlannerError('SPACECRAFT_FAULT_INVALID', 'Доля деградации не уменьшается и не превышает 1')
                operations.append((['resources', 'solar_array', 'degradation_fraction'], value))
            else:
                if set(fault) != {'type', 'solar_generation_w'}:
                    raise PlannerError('SPACECRAFT_FAULT_INVALID', 'Для явной мощности задайте solar_generation_w')
                value, original = fault['solar_generation_w'], resources['solar_generation_w']
                edges = sorted(fault_profile(value, scenario.horizon_s) | fault_profile(original, scenario.horizon_s))
                if any(piecewise_value(value, (a+b)/2) > piecewise_value(original, (a+b)/2) for a, b in pairwise(edges)):
                    raise PlannerError('SPACECRAFT_FAULT_INVALID', 'Сниженная мощность не может превышать исходную на части горизонта')
                operations.append((['resources', 'solar_generation_w'], value))
        else:
            required = {'type', 'capacity_ah', 'initial_charge_ah'}
            if not required <= fault.keys() or set(fault) - required - {'reserve_ah', 'critical_ah'}:
                raise PlannerError('SPACECRAFT_FAULT_INVALID', 'Задайте capacity_ah, initial_charge_ah и при необходимости явные reserve_ah/critical_ah')
            original = resources['battery']
            battery = dict(original)
            for field in fault.keys() - {'type'}:
                battery[field] = _number(fault[field], field)
            if (not 0 < battery['capacity_ah'] <= original['capacity_ah']
                    or not 0 <= battery['initial_charge_ah'] <= min(battery['capacity_ah'], original['initial_charge_ah'])
                    or not 0 <= battery['critical_ah'] <= battery['reserve_ah'] <= battery['capacity_ah']):
                raise PlannerError('SPACECRAFT_FAULT_INVALID', 'Ёмкость не увеличивается; заряд не создаётся и не обрезается; critical ≤ reserve ≤ capacity')
            operations.extend((['resources', 'battery', key], battery[key]) for key in sorted(fault.keys() - {'type'}))
    if data_events:
        operations.append((['observation_failures'], [*scenario.config.get('observation_failures', []), *data_events]))
    for field, added, validate in (
        ('hardware_failures', hardware_events, hardware_timeline),
        ('ground_station_unavailability', station_events, compile_station_events),
        ('dump_stabilization_failures', dump_events, compile_dumps),
    ):
        if added:
            # Only new events must be in the future. Check the combined history for conflicts.
            validate(scenario, added, schedule=schedule)
            events = [*scenario.config.get(field, []), *added]
            checked = validate(scenario, events, schedule=schedule, prefix=True)
            operations.append(([field], checked[0] if field == 'hardware_failures' else checked))
    # Доступность наблюдений и аппаратуры ограничивает L2/L3 и при выключенной науке.
    # Если L4 выбран, он обязан подтвердить поддержку соответствующих масок данных.
    if registry is not None and scenario.profile.observation and (data_events or hardware_events or station_events):
        observer = registry.resolve('observation', scenario)
        validator = getattr(observer, 'validate_data_faults', None)
        if callable(validator):
            validator(scenario, registry, schedule=schedule, kinds={event['type'] for event in [*data_events, *hardware_events, *station_events]})
    paths = [tuple(path) for path, value in operations]
    if len(paths) != len(set(paths)):
        raise PlannerError('SPACECRAFT_FAULT_INVALID', 'Несколько отказов назначают один физический вход')
    return operations


def apply_failures(schedule, failures):
    """Изменять только принадлежащий реализации clone плана, сохраняя команды."""
    if any(isinstance(fault, dict) and fault.get('type') == PARAMETER_FAULT for fault in failures):
        raise PlannerError('FAULT_REALIZATION_REQUIRED', 'Распределение SOAP требует выборки общего MC ансамбля')
    for path, value in compile_failures(schedule.scenario, failures, schedule=schedule):
        target = schedule.scenario.config
        for key in path[:-1]:
            target = target[key]
        target[path[-1]] = deepcopy(value)


def validate_named_failures(scenario, registry, configuration, *, schedule=None):
    """Именованный вход не может быть незаметно перезаписан raw/случайным входом."""
    for stratum in configuration.get('fault_strata', []):
        operations = compile_failures(scenario, stratum.get('failures', []), schedule=schedule, registry=registry)
        override = sampling_override(scenario, stratum)
        distribution = override['distribution'] if override is not None else configuration
        raw_paths = [tuple(change['path']) for change in stratum.get('changes', [])]
        raw_paths += [tuple(parameter['path']) for parameter in distribution.get('parameters', [])]
        for path, value in operations:
            named = tuple(path)
            if any(named[:len(raw)] == raw or raw[:len(named)] == named for raw in raw_paths):
                raise PlannerError('FAULT_PARAMETER_CONFLICT', 'Отказ и changes/parameters назначают один вход', path=path)
