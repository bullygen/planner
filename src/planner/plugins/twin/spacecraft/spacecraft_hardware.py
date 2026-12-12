"""L3 spacecraft/svlbi: отключение приёмников, криоконтуров, SSD и БРТК.

Потребление после отказа — явно заданный полный профиль нагрузки шины.
Из неаддитивной таблицы штатного форматтера мощности узлов не вычитаются.
Запись исправных приёмников сохраняет свои явно заданные fs/nbits/routing.
"""

import math

from planner.errors import PlannerError
from planner.physics.instrumentation.instrument_bands import cryogenic_groups
from planner.physics.instrumentation.instrument_bands import declared_receiver_groups
from planner.plugins.twin.spacecraft.spacecraft_links import CHANNEL_FAULTS
from planner.plugins.twin.spacecraft.spacecraft_links import channel_bindings

KINDS = ('cryocooler_failure', 'one_receiver_group_failure', 'formatter_storage_group_failure', *CHANNEL_FAULTS)


def nonnegative(value, field):
    """Инженерные входы не принимают bool, NaN, бесконечности и строковые числа."""
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise PlannerError("PHYSICAL_INPUT_INVALID", "Нужно конечное неотрицательное число", field=field)
    return value


def piecewise_value(profile, time_s):
    """Кусочно-постоянный инженерный профиль; запрещены дырки и неявная экстраполяция."""
    matches = [p for p in profile if p["start_s"] <= time_s < p["end_s"]]
    if len(matches) != 1:
        raise PlannerError("PHYSICAL_INPUT_MISSING", "Профиль не покрывает интервал единственным значением", time_s=time_s)
    return float(matches[0]["value"])


def profile_edges(profile, horizon_s):
    """Проверить весь профиль до интегрирования, включая пересечения между узлами."""
    for item in profile:
        for key in ("start_s", "end_s"):
            if type(item[key]) not in (float, int) or not math.isfinite(item[key]):
                raise PlannerError("PHYSICAL_INPUT_INVALID", "Границы профиля должны быть конечными")
        if item["start_s"] >= item["end_s"]:
            raise PlannerError("PHYSICAL_INPUT_INVALID", "Интервал профиля должен иметь положительную длину")
        nonnegative(item["value"], "profile.value")
    covered, edges = 0., set()
    for item in sorted(profile, key=lambda p: p["start_s"]):
        start, finish = max(0., item["start_s"]), min(horizon_s, item["end_s"])
        if finish <= start:
            continue
        if start != covered:
            raise PlannerError("PHYSICAL_INPUT_MISSING", "Профиль содержит разрыв или перекрытие", time_s=covered)
        covered = finish
        edges.update((start, finish))
    if covered != horizon_s:
        raise PlannerError("PHYSICAL_INPUT_MISSING", "Профиль не покрывает горизонт", time_s=covered)
    return edges


def fault_profile(profile, horizon_s):
    """Validate all intervals of the declared fault load before integration."""
    if not isinstance(profile, list) or any(not isinstance(row, dict) or set(row) != {'start_s', 'end_s', 'value'} for row in profile):
        raise PlannerError('SPACECRAFT_FAULT_INVALID', 'Нужен профиль мощности start_s/end_s/value в W')
    return profile_edges(profile, horizon_s)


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
    return hardware_timeline(scenario, failures, schedule=schedule, prefix=prefix)[0]


def hardware_timeline(scenario, failures, *, schedule=None, prefix=False):
    """Return ordered events and the integration boundaries of their power profiles."""
    times, edges = {}, set()
    groups = len(scenario.config['resources']['storage']['capacity_bytes'])
    receiver_groups = declared_receiver_groups(scenario.config['resources'].get('formatter', {}))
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
        edges.update(fault_profile(event['load_w'], scenario.horizon_s))
    if schedule is not None and failures:
        from planner.plugins.twin.spacecraft.spacecraft_storage import stream_band
        for action in schedule.actions:
            if action.kind.startswith('downlink') and any(event['type'] in CHANNEL_FAULTS for event in failures):
                channel_bindings(action, required=True)
            if (action.parameters.get('produces_observations') or action.kind in ('calibration', 'calibration_scan')) and 'recording_streams' not in action.parameters:
                raise PlannerError('STORAGE_LINEAGE_INPUT_MISSING', 'Для аппаратного отказа наблюдение требует явной модели recording_streams; [] означает явно заданное отсутствие записи в SSD', action_id=action.name)
            for stream in action.parameters.get('recording_streams', []):
                stream_band(action, stream)
    edges.update(times)
    return sorted(failures, key=lambda event: event['at_s']), edges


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
