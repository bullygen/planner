"""L3 spacecraft/svlbi: отключение приёмников, криоконтуров, SSD и БРТК.

Потребление после отказа — явно заданный полный профиль нагрузки шины.
Из неаддитивной таблицы штатного форматтера мощности узлов не вычитаются.
Запись исправных приёмников сохраняет свои явно заданные fs/nbits/routing.
"""

import math

from mission_planner.errors import PlannerError
from mission_planner.physics.instrumentation.instrument_bands import cryogenic_groups
from mission_planner.physics.instrumentation.instrument_bands import declared_receiver_groups
from mission_planner.plugins.twin.spacecraft.spacecraft_links import CHANNEL_FAULTS
from mission_planner.plugins.twin.spacecraft.spacecraft_links import channel_bindings

KINDS = ('cryocooler_failure', 'one_receiver_group_failure', 'formatter_storage_group_failure', *CHANNEL_FAULTS)


def cryocooler_available(configuration):
    """Явный флаг 4-K контура; строка 'false' не означает работающий холодильник."""
    resources = configuration.get('resources')
    value = resources.get('cryocooler_available') if isinstance(resources, dict) else None
    if type(value) is not bool:
        raise PlannerError('PHYSICAL_INPUT_INVALID',
            'resources.cryocooler_available должен быть явно задан как true или false',
            field='resources.cryocooler_available')
    return value


def compile_events(scenario, failures, *, schedule=None, prefix=False):
    """Проверить события до интегрирования; prefix не меняет исходную ось времени."""
    times = {}
    groups = len(scenario.config['resources']['storage']['capacity_bytes'])
    receiver_groups = declared_receiver_groups(scenario.config['resources'].get('formatter', {}))
    from mission_planner.plugins.twin.spacecraft.spacecraft_resources import _profile_edges
    for event in failures:
        if not isinstance(event, dict) or event.get('type') not in KINDS:
            raise PlannerError('SPACECRAFT_FAULT_INVALID', 'Неизвестный аппаратный отказ')
        required = {'type', 'at_s', 'load_w'}
        if event['type'] == 'one_receiver_group_failure':
            required.add('band')
        elif event['type'] == 'formatter_storage_group_failure':
            required.add('group_indices')
        if set(event) != required:
            raise PlannerError('SPACECRAFT_FAULT_INVALID', 'Нужны точный момент, полный профиль load_w и идентификатор отказавшего узла', required=sorted(required))
        at = event['at_s']
        if (type(at) not in (int, float) or not math.isfinite(at) or at < 0 or
                not prefix and not scenario.config.get('past_until_s', 0.) <= at < scenario.horizon_s):
            raise PlannerError('SPACECRAFT_FAULT_INVALID', 'Момент отказа должен лежать в будущем горизонте')
        if at in times and times[at] != event['load_w']:
            raise PlannerError('SPACECRAFT_FAULT_INVALID', 'Одновременные отказы требуют одинакового полного load_w для их совместного состояния')
        times[at] = event['load_w']
        if 'band' in event and (not isinstance(event['band'], str) or event['band'] not in receiver_groups):
            raise PlannerError('SPACECRAFT_FAULT_INVALID', 'Неизвестная группа приёмников')
        if 'group_indices' in event:
            value = event['group_indices']
            if not isinstance(value, list) or not value or any(type(i) is not int or not 0 <= i < groups for i in value) or len(set(value)) != len(value):
                raise PlannerError('SPACECRAFT_FAULT_INVALID', 'Нужны уникальные индексы существующих групп SSD, начиная с 0')
        profile = event['load_w']
        if not isinstance(profile, list) or any(not isinstance(row, dict) or set(row) != {'start_s', 'end_s', 'value'} for row in profile):
            raise PlannerError('SPACECRAFT_FAULT_INVALID', 'load_w — полный кусочно-постоянный профиль мощности в W')
        _profile_edges(profile, scenario.horizon_s)
    if schedule is not None and failures:
        from mission_planner.plugins.twin.spacecraft.spacecraft_storage import stream_band
        for action in schedule.actions:
            if action.kind.startswith('downlink') and any(event['type'] in CHANNEL_FAULTS for event in failures):
                channel_bindings(action, required=True)
            if (action.parameters.get('produces_observations') or action.kind in ('calibration', 'calibration_scan')) and 'recording_streams' not in action.parameters:
                raise PlannerError('STORAGE_LINEAGE_INPUT_MISSING', 'Для аппаратного отказа наблюдение требует явной модели recording_streams; [] означает явно заданное отсутствие записи в SSD', action_id=action.name)
            for stream in action.parameters.get('recording_streams', []):
                stream_band(action, stream)
    return sorted(failures, key=lambda event: event['at_s'])


def disabled_bands(events, time_s, *, cryogenic=('GP4', 'GP5')):
    """Отключить только объявленные зависимые группы; radio default сохранён."""
    result = set()
    for event in events:
        if event['at_s'] <= time_s:
            if event['type'] == 'cryocooler_failure':
                result.update(cryogenic)
            elif event['type'] == 'one_receiver_group_failure':
                result.add(event['band'])
    return result


def data_losses(schedule, events):
    """Отсутствие данных отключённого приёмника не отменяет движение корпуса."""
    result = []
    cold = cryogenic_groups(schedule.scenario.config['resources']) if any(event['type'] == 'cryocooler_failure' for event in events) else ()
    for action in schedule.actions:
        for band in action.parameters.get('bands', []):
            starts = [event['at_s'] for event in events if band in disabled_bands([event], event['at_s'], cryogenic=cold)]
            if starts:
                start, end = max(action.start_s, min(starts)), min(action.get_end_s(), schedule.scenario.horizon_s)
                if start < end:
                    result.append({'action_id': action.name, 'band': band, 'start_s': start, 'end_s': end,
                                   'reason': 'receiver_powered_off'})
    return result
