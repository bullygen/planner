"""L3/L4 spacecraft/svlbi: доступность бортовых каналов и наземных станций.

Отказ передатчика отключает канал; потребление задаётся аппаратным событием.
Недоступность станции прекращает приём/наблюдения на Земле, сохраняя команды
и потребление борта. ID станции един для downlink и science, если это один объект.
"""

import math

from mission_planner.errors import PlannerError

CHANNEL_FAULTS = ('downlink_a_failure', 'downlink_b_failure')
STATION_FAULT = 'ground_station_unavailable'


def channel_bindings(action, *, required=False, stations_required=False):
    """Каждой скорости соответствует явный канал; неоднозначные legacy списки не угадываются."""
    rates = action.parameters.get('channel_rates_bps', [])
    if not rates or any(type(rate) not in (int, float) or not math.isfinite(rate) or rate <= 0 for rate in rates):
        raise PlannerError('DOWNLINK_INVALID', 'Скорости каналов должны быть конечными и положительными')
    channels = action.parameters.get('channel_ids')
    if channels is None:
        channels = [action.kind[-1]] if action.kind in ('downlink_a', 'downlink_b') and len(rates) == 1 else [None] * len(rates)
    if (not isinstance(channels, list) or len(channels) != len(rates) or
            any(value not in ('a', 'b', None) for value in channels) or
            len([value for value in channels if value is not None]) != len({value for value in channels if value is not None}) or
            required and None in channels):
        raise PlannerError('DOWNLINK_CHANNEL_BINDING_MISSING', 'Нужен уникальный channel_ids из a/b для каждого channel_rates_bps; порядок не подразумевается', action_id=action.name)
    if action.kind in ('downlink_a', 'downlink_b') and channels != [action.kind[-1]]:
        raise PlannerError('DOWNLINK_CHANNEL_BINDING_INVALID', 'kind и channel_ids называют разные каналы', action_id=action.name)
    links = action.parameters.get('ground_links', [])
    if not isinstance(links, list) or any(not isinstance(link, dict) for link in links):
        raise PlannerError('DOWNLINK_STATION_BINDING_MISSING', 'ground_links должен быть списком описаний линий')
    result = []
    for channel, rate in zip(channels, rates, strict=True):
        candidates = [link for link in links if channel is not None and link.get('channel_id') == channel]
        if not candidates and len(rates) == len(links) == 1 and links[0].get('channel_id') in (None, channel):
            candidates = links
        station = candidates[0].get('station_id') if len(candidates) == 1 else None
        if stations_required and (not isinstance(station, str) or not station):
            raise PlannerError('DOWNLINK_STATION_BINDING_MISSING', 'Каждый канал требует единственной ground_link со station_id; составной downlink также требует channel_id', action_id=action.name)
        result.append({'channel_id': channel, 'rate_bps': rate, 'station_id': station})
    return result


def compile_station_events(scenario, events, *, schedule=None, prefix=False):
    """Интервалы внешней недоступности не меняют мощность и состояние борта."""
    if not isinstance(events, list):
        raise PlannerError('STATION_FAULT_INVALID', 'События недоступности станций должны быть списком')
    if not events:
        return []
    known = {station['station_id'] for station in scenario.config.get('stations', [])}
    if schedule is not None:
        # Миссия сохраняет каталог baseline в неизменяемом контексте сеанса.
        for placement in schedule.blocks:
            contract = placement.node.contract
            science = contract.science_contract if contract else {}
            if science.get('scenario') == 'svlbi':
                raw = science['source_context']['scenario']
                config = raw.config if hasattr(raw, 'config') else raw['config']
                known.update(station['station_id'] for station in config.get('stations', []))
        for action in schedule.actions:
            if action.kind.startswith('downlink'):
                known.update(row['station_id'] for row in channel_bindings(action, stations_required=True))
    for event in events:
        if not isinstance(event, dict) or set(event) != {'type', 'station_ids', 'start_s', 'end_s'} or event['type'] != STATION_FAULT:
            raise PlannerError('STATION_FAULT_INVALID', 'Нужны type, station_ids, start_s, end_s')
        ids = event['station_ids']
        if not isinstance(ids, list) or not ids or any(not isinstance(key, str) or not key for key in ids) or len(set(ids)) != len(ids):
            raise PlannerError('STATION_FAULT_INVALID', 'Нужен непустой список уникальных ID станций')
        start, end = event['start_s'], event['end_s']
        if (any(type(value) not in (int, float) or not math.isfinite(value) for value in (start, end)) or
                not 0 <= start < end or not prefix and not scenario.config.get('past_until_s', 0.) <= start < end <= scenario.horizon_s):
            raise PlannerError('STATION_FAULT_INVALID', 'Недоступность должна лежать в будущем горизонте')
        if schedule is not None and set(ids) - known:
            raise PlannerError('STATION_FAULT_INVALID', 'Станция не найдена среди baseline и привязок downlink', station_ids=sorted(set(ids)-known))
    return events


def station_intervals(config, station_id, start, end):
    """Вычесть интервалы внешней недоступности без сетки и эвристики видимости."""
    removed = sorted((max(start, event['start_s']), min(end, event['end_s']))
                     for event in config.get('ground_station_unavailability', []) if station_id in event['station_ids'])
    result, current = [], start
    for begin, finish in removed:
        if finish <= begin:
            continue
        if current < begin:
            result.append([current, begin])
        current = max(current, finish)
    if current < end:
        result.append([current, end])
    return result


def channel_states(action, config, time_s, *, geometry_failed=False):
    """Раздельный статус каналов; геометрический запрет продолжает иметь приоритет."""
    hardware = [event for event in config.get('hardware_failures', []) if event['type'] in CHANNEL_FAULTS]
    stations = config.get('ground_station_unavailability', [])
    states = channel_bindings(action, required=bool(hardware), stations_required=bool(stations))
    failed = {event['type'].split('_')[1] for event in hardware if event['at_s'] <= time_s}
    for row in states:
        reason = 'geometry_unconfirmed' if geometry_failed else 'transmitter_powered_off' if row['channel_id'] in failed else None
        if reason is None and any(row['station_id'] in event['station_ids'] and event['start_s'] <= time_s < event['end_s'] for event in stations):
            reason = 'ground_station_unavailable'
        row.update(status='unavailable' if reason else 'active', reason=reason)
    return states
