"""L3 spacecraft/svlbi: идентичность синхронно дублируемого потока двух БРТК.

Это учёт уникальных данных, не радиотехническая модель. Разные stream_id
считаются разными данными. У общего потока совпадают интервал, темп и routing.
"""

import math

from mission_planner.errors import PlannerError


def duplicate_groups(activities, *, placed):
    groups = {}
    for action in activities:
        identity = action.parameters.get('data_stream_id')
        if identity is None:
            continue
        if (not isinstance(identity, str) or not identity or not action.kind.startswith('downlink')
                or action.parameters.get('data_mode') != 'duplicate'):
            raise PlannerError('DOWNLINK_STREAM_INVALID', 'data_stream_id задаёт непустой ID общего duplicate потока')
        groups.setdefault(identity, []).append(action)
    for group in groups.values():
        first = group[0]
        fields = ('channel_rates_bps', 'group_fractions')
        if (len(first.parameters.get('channel_rates_bps', [])) != 1
                or any(a.duration_s != first.duration_s or any(a.parameters.get(k) != first.parameters.get(k) for k in fields)
                       or placed and a.start_s != first.start_s for a in group)):
            raise PlannerError('DOWNLINK_STREAM_INVALID', 'Копии потока требуют одинаковых интервала, темпа одного канала и маршрутизации SSD')
    return groups


def transfer_flows(active, states):
    """Разложить активные каналы на уникальные потоки и их синхронные копии.

    Идентификатор канала не угадывается по порядку массива. Неименованные
    каналы сохраняют общий баланс, но не дают атрибуции объёма A/B.
    """
    result, duplicate, occupied = [], {}, set()
    for action in active:
        if not action.kind.startswith('downlink'):
            continue
        channels = [row for row in states[action.name] if row['status'] == 'active']
        for channel in channels:
            identity = channel['channel_id']
            if identity is not None:
                if identity in occupied:
                    raise PlannerError('DOWNLINK_CHANNEL_CONFLICT', 'Один БРТК занят несколькими одновременными действиями', channel_id=identity)
                occupied.add(identity)
        if not channels:
            continue
        mode = action.parameters['data_mode']
        route = action.parameters['group_fractions']
        if mode == 'independent':
            result.extend({'rate_bytes_s': row['rate_bps'] / 8, 'group_fractions': route,
                           'channel_ids': [row['channel_id']], 'flow_id': action.name + ':' + str(row['channel_id']),
                           'destinations': [{'action_id': action.name, 'channel_id': row['channel_id'], 'station_id': row['station_id']}]}
                          for row in channels)
        elif mode == 'duplicate':
            key = ('shared', action.parameters['data_stream_id']) if 'data_stream_id' in action.parameters else ('action', action.name)
            rate = min(row['rate_bps'] for row in channels) / 8
            if key not in duplicate:
                duplicate[key] = {'rate_bytes_s': rate, 'group_fractions': route, 'channel_ids': [],
                                  'flow_id': ':'.join(key), 'destinations': []}
                result.append(duplicate[key])
            duplicate[key]['channel_ids'].extend(row['channel_id'] for row in channels)
            duplicate[key]['destinations'].extend({'action_id': action.name, 'channel_id': row['channel_id'],
                                                   'station_id': row['station_id']} for row in channels)
        else:
            raise PlannerError('DOWNLINK_INVALID', 'Укажите independent или duplicate')
    return result


def transmitted_volumes(flows, sent_bytes, dt, *, readout_policy=None):
    """Числовой учёт без содержимого наблюдений и без выдуманного арбитра SSD.

    Одна очередь обслуживает один поток либо полностью покрывает все запросы:
    тогда объёмы каналов однозначны. При недостатке данных для нескольких
    независимых потоков распределение неизвестно. Уникальный объём известен
    и в этом случае. Синхронные копии освобождают очередь только один раз.
    """
    totals = {'a': 0., 'b': 0.}
    reasons = set()

    def attribute(flow, delivered, reason=None):
        identities = flow['channel_ids']
        if None in identities:
            identities = ('a', 'b')
            reason = 'channel_unbound'
        if reason:
            reasons.add(reason)
        for channel in identities:
            if reason:
                totals[channel] = None
            elif totals[channel] is not None:
                totals[channel] += delivered

    for group, sent in enumerate(sent_bytes):
        if type(sent) not in (int, float) or not math.isfinite(sent) or sent < 0:
            raise PlannerError('DOWNLINK_ACCOUNTING_INVALID', 'Нужен конечный неотрицательный переданный объём')
        if not sent:
            continue
        requests = [(flow, float(flow['rates_bytes_s'][group]) * dt) for flow in flows
                    if flow['rates_bytes_s'][group] > 0]
        demand = math.fsum(volume for _, volume in requests)
        if not demand > 0 or not math.isfinite(demand):
            raise PlannerError('DOWNLINK_ACCOUNTING_INVALID', 'Переданный объём не имеет запроса чтения')
        full = math.isclose(sent, demand, rel_tol=1e-12, abs_tol=0.)
        if sent > demand and not full:
            raise PlannerError('DOWNLINK_ACCOUNTING_INVALID', 'Переданный объём превышает запрос чтения')
        if len(requests) == 1:
            attribute(requests[0][0], sent)
        elif full:
            for flow, volume in requests:
                attribute(flow, volume)
        elif readout_policy == 'proportional':
            for flow, volume in requests:
                attribute(flow, sent * volume / demand)
        else:
            for flow, _ in requests:
                attribute(flow, None, 'shared_queue_arbitration_unspecified')
    return {'downlink_' + key + '_bytes': value for key, value in totals.items()} | {
        'downlink_accounting_unavailable_reasons': sorted(reasons)}


def readout_routes(flows, group, clock, *, readout_policy=None):
    """Адресные доли одного FIFO-префикса; копии получают одну и ту же долю.

    proportional делит каждый элемент непрерывного потока пропорционально
    скоростям чтения группы. Без этого явного правила содержимое нескольких
    независимых потоков остаётся неизвестным, даже при известных объёмах.
    """
    from mission_planner.plugins.twin.spacecraft.spacecraft_delivery_clock import station_clock
    selected = sorted((flow for flow in flows if flow['rates_bytes_s'][group] > 0), key=lambda flow: flow['flow_id'])
    if not selected:
        return []
    if len(selected) > 1 and readout_policy != 'proportional':
        clocks = [station_clock(clock, row['station_id']) for flow in selected for row in flow['destinations']]
        receivers = {value.get('receiver_id') for value in clocks}
        equivalent = (len(receivers) == 1 and None not in receivers and
                      all(value.get('status') == 'VALID' for value in clocks) and
                      len({value['latency_s'] for value in clocks}) == 1)
        return [{'station_id': None, 'channel_id': None, 'transmission_action_id': None, 'receiver_id': None,
                 'possible_receiver_ids': None if None in receivers else sorted(receivers),
                 'fragment_start': None, 'fragment_end': None, 'latency_s': None,
                 'routing_status': 'UNKNOWN', 'coverage_status': 'UNKNOWN', 'reason': 'shared_queue_allocation_unspecified',
                 **({'receiver_id': next(iter(receivers)), 'fragment_start': 0., 'fragment_end': 1.,
                     'latency_s': clocks[0]['latency_s'], 'coverage_status': 'KNOWN',
                     'reason': 'common_endpoint_equal_clock'} if equivalent else {})}]
    total = math.fsum(float(flow['rates_bytes_s'][group]) for flow in selected)
    routes, left = [], 0.
    for index, flow in enumerate(selected):
        right = 1. if index == len(selected) - 1 else left + float(flow['rates_bytes_s'][group]) / total
        if not 0 <= left < right <= 1.:
            raise PlannerError('DOWNLINK_ACCOUNTING_INVALID', 'Доли чтения вне численной области')
        for destination in flow['destinations']:
            route = station_clock(clock, destination['station_id'])
            routes.append({'station_id': destination['station_id'], 'channel_id': destination['channel_id'],
                'transmission_action_id': destination['action_id'], 'receiver_id': route.get('receiver_id'),
                'fragment_start': left, 'fragment_end': right,
                'latency_s': route.get('latency_s') if route.get('status') == 'VALID' else None,
                'routing_status': 'KNOWN' if destination['station_id'] is not None else 'UNKNOWN',
                'coverage_status': 'KNOWN' if destination['station_id'] is not None and route.get('receiver_id') is not None else 'UNKNOWN',
                'reason': route.get('reason')})
        left = right
    return routes
