"""Explicit observing instruments sharing the existing antenna drive state.

The mechanical model has a single pointing axis and station reference point.
It does not acquire a new drive, receiver sensitivity or measurement generator
merely because a component was drawn on the board.
"""

import math
from copy import deepcopy

from planner.domain import ExperimentIntent, ScenarioSnapshot
from planner.errors import PlannerError


def instrument_definitions(source):
    scene = source.scenario if isinstance(source, ExperimentIntent) else source
    if not isinstance(scene, ScenarioSnapshot):
        raise PlannerError('SYSTEM_INSTRUMENT_INVALID', 'Нужен физический вход или его ScenarioSnapshot')
    values = scene.config.get('system_instruments', {})
    if not isinstance(values, dict):
        raise PlannerError('SYSTEM_INSTRUMENT_INVALID', 'Нужен словарь объявленных приборов')
    stations = {station['station_id'] for station in scene.config['stations']}
    for name, item in values.items():
        required = {'title', 'carrier_id', 'mount', 'observation_contract', 'measurement_model'}
        if (not isinstance(name, str) or not name.strip() or not isinstance(item, dict) or set(item) != required
                or not isinstance(item['title'], str) or not item['title'].strip()
                or not isinstance(item['carrier_id'], str) or item['carrier_id'] not in stations):
            raise PlannerError('SYSTEM_INSTRUMENT_INVALID', 'Нужны ID, название и существующий носитель прибора')
        mount = item['mount']
        if not isinstance(mount, dict) or set(mount) != {'position_m', 'quaternion_wxyz'}:
            raise PlannerError('SYSTEM_INSTRUMENT_INVALID', 'Задайте положение и поворот прибора')
        for field, length in (('position_m', 3), ('quaternion_wxyz', 4)):
            numbers = mount[field]
            if (not isinstance(numbers, list) or len(numbers) != length
                    or any(type(value) not in (int, float) or not math.isfinite(value) for value in numbers)):
                raise PlannerError('SYSTEM_INSTRUMENT_INVALID', 'Размещение требует конечных векторов SI')
        if not math.isclose(math.hypot(*mount['quaternion_wxyz']), 1., abs_tol=1e-8, rel_tol=0.):
            raise PlannerError('SYSTEM_INSTRUMENT_INVALID', 'Кватернион wxyz должен быть единичным')
        contract = item['observation_contract']
        if (not isinstance(contract, dict) or set(contract) - {'recorder'} != {'available', 'unavailable', 'exclusive_resources'}
                or contract['available'] is not None and type(contract['available']) is not bool
                or not isinstance(contract['unavailable'], list)
                or not isinstance(contract['exclusive_resources'], list)
                or any(not isinstance(key, str) or not key for key in contract['exclusive_resources'])
                or len(set(contract['exclusive_resources'])) != len(contract['exclusive_resources'])):
            raise PlannerError('SYSTEM_INSTRUMENT_INVALID', 'Укажите доступность, интервалы отказов и исключительные ресурсы прибора')
        if 'recorder' in contract:
            from planner.plugins.twin.antenna.station_recording import validate
            validate(contract['recorder'])
        for pair in contract['unavailable']:
            if (not isinstance(pair, list) or len(pair) != 2
                    or any(type(value) not in (int, float) or not math.isfinite(value) for value in pair)
                    or not 0 <= pair[0] < pair[1] <= scene.horizon_s):
                raise PlannerError('SYSTEM_INSTRUMENT_INVALID', 'Интервалы прибора задаются в пределах общего горизонта')
        model = item['measurement_model']
        if model is not None:
            from planner.plugins.science.instruments import validate_measurement_model
            validate_measurement_model(model)
    return deepcopy(values)


def attach_observing_instrument(intent, *, instrument_id, title, carrier_id, position_m,
                               quaternion_wxyz, observation_contract, measurement_model=None):
    """Return a copied input with a named instrument; keep the carrier physics.

None explicitly means that a measurement model has not been supplied. The
source's global observation profile is never substituted for this instrument.
"""
    result = intent.clone()
    values = instrument_definitions(result)
    if not isinstance(instrument_id, str) or not instrument_id.strip():
        raise PlannerError('SYSTEM_INSTRUMENT_INVALID', 'Нужно непустое имя прибора')
    if instrument_id in values:
        raise PlannerError('SYSTEM_INSTRUMENT_DUPLICATE', 'Прибор уже объявлен')
    values[instrument_id] = {'title': title, 'carrier_id': carrier_id,
        'mount': {'position_m': deepcopy(position_m), 'quaternion_wxyz': deepcopy(quaternion_wxyz)},
        'observation_contract': deepcopy(observation_contract), 'measurement_model': deepcopy(measurement_model)}
    result.scenario.config['system_instruments'] = values
    instrument_definitions(result)
    return result


def check_mount(item, mount=None):
    expected = item['mount']
    if mount is not None:
        same_rotation = any(all(math.isclose(a, sign * b, rel_tol=0., abs_tol=1e-10)
                               for a, b in zip(mount['quaternion_wxyz'], expected['quaternion_wxyz'], strict=True))
                            for sign in (1., -1.))
        if mount['position_m'] != expected['position_m'] or not same_rotation:
            raise PlannerError('SYSTEM_INSTRUMENT_MOUNT_MISMATCH', 'Размещение отличается от закреплённого входа')
    # Local X is the existing antenna boresight. Roll around X is available to
    # the measurement model; an offset axis needs a provider that models it.
    if any(value != 0 for value in expected['position_m']):
        raise PlannerError('SYSTEM_INSTRUMENT_OFFSET_UNSUPPORTED', 'Эта модель использует опорную точку антенны')
    if any(abs(value) > 1e-10 for value in expected['quaternion_wxyz'][2:]):
        raise PlannerError('SYSTEM_INSTRUMENT_AXIS_UNSUPPORTED', 'Эта модель наводит общую ось X; другая ось требует своего провайдера')


def selected_instruments(scene, parameters, resources, *, definitions=None):
    """Validate explicit participants without counting a carrier twice."""
    ids = parameters.get('instrument_ids')
    if 'system_instruments' not in scene.config and ids is None:
        return {}  # Preserve saved legacy station-as-instrument programs.
    values = instrument_definitions(scene) if definitions is None else definitions
    if (not isinstance(ids, list) or not ids or any(not isinstance(key, str) or key not in values for key in ids)
            or len(set(ids)) != len(ids)):
        raise PlannerError('SYSTEM_INSTRUMENT_REQUIRED', 'Наблюдение должно явно выбирать объявленные приборы')
    owners = {values[key]['carrier_id'] for key in ids}
    if owners != set(resources) or len(resources) != len(set(resources)):
        raise PlannerError('SYSTEM_INSTRUMENT_CARRIER_MISMATCH', 'Ресурсы наблюдения должны совпадать с носителями приборов')
    occupied = set()
    for key in ids:
        item = values[key]
        check_mount(item)
        shared = {(item['carrier_id'], resource) for resource in item['observation_contract']['exclusive_resources']}
        if shared & occupied:
            raise PlannerError('SYSTEM_INSTRUMENT_RESOURCE_CONFLICT', 'Выбранные приборы требуют один исключительный ресурс')
        occupied.update(shared)
    return {key: values[key] for key in ids}


def check_instrument_interval(scene, parameters, resources, start_s, end_s, *, definitions=None):
    for name, item in selected_instruments(scene, parameters, resources, definitions=definitions).items():
        contract = item['observation_contract']
        if contract['available'] is None:
            raise PlannerError('INSTRUMENT_AVAILABILITY_UNKNOWN', 'Доступность прибора неизвестна', instrument_id=name)
        if not contract['available'] or any(start_s < end and begin < end_s for begin, end in contract['unavailable']):
            raise PlannerError('INSTRUMENT_UNAVAILABLE', 'Прибор недоступен на интервале', instrument_id=name)
