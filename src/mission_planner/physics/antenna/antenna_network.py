"""Antennaarray L3: число доступных станций, отдельно от механики и L4 науки.

Контракт vision_antennaarray §31: R(t) = N_available(t) - N_min. R >= 1 —
необходимое условие N-1 по числу станций, не гарантия видимости, возможности
перенаведения, идентифицируемости ПВЗ или успеха repair. Ресурсы КА не нужны.
"""

from collections import defaultdict
import math

from mission_planner.errors import PlannerError


def minimum_stations(config):
    """Минимум участников задаёт пользователь; физический канал проверяет свой вход."""
    if 'legacy_two_station_mode' in config:
        raise PlannerError('NETWORK_AVAILABILITY_INVALID',
                           'Укажите minimum_stations_per_science_scan явно вместо legacy_two_station_mode')
    minimum = config.get('minimum_stations_per_science_scan')
    if type(minimum) is not int or minimum < 1:
        raise PlannerError('STATION_COUNT', 'Нужен положительный целый минимум участников')
    return minimum


def network_availability(scenario, *, begin_s=0., include_intervals=True):
    """Посчитать интервалы постоянного N по границам outages, без временной сетки.

    Весь явно подключённый station pool учитывается независимо от выбранного
    состава скана. Пересечения интервалов не вычитают станцию несколько раз.
    Недоступность наблюдений и недоступность привода одинаково исключают
    станцию из этого счётчика, но их физическая семантика не изменяется.
    """
    if scenario.scenario != 'antennaarray':
        raise PlannerError('SCENARIO_UNSUPPORTED', 'Счётчик станций относится только к antennaarray')
    config, end_s = scenario.config, scenario.horizon_s
    if any(type(x) not in (int, float) or not math.isfinite(x) for x in (begin_s, end_s)) or not 0 <= begin_s < end_s:
        raise PlannerError('NETWORK_AVAILABILITY_INVALID', 'Нужен непустой интервал внутри горизонта')
    minimum = minimum_stations(config)
    stations = config.get('stations')
    if not isinstance(stations, list) or any(not isinstance(s, dict) for s in stations):
        raise PlannerError('NETWORK_AVAILABILITY_INVALID', 'Нужен список подключённых станций')
    ids = [s.get('station_id') for s in stations]
    if any(not isinstance(key, str) or not key for key in ids) or len(set(ids)) != len(ids):
        raise PlannerError('NETWORK_AVAILABILITY_INVALID', 'station_id должны быть непустыми и уникальными')
    events, blocked, enabled = defaultdict(list), {}, set()
    events[begin_s]; events[end_s]
    for station in stations:
        key = station['station_id']
        if any(type(station.get(flag, True)) is not bool for flag in ('available', 'enabled')):
            raise PlannerError('NETWORK_AVAILABILITY_INVALID', 'available/enabled должны быть boolean', station_id=key)
        if station.get('available', True) and station.get('enabled', True):
            enabled.add(key)
        blocked[key] = 0
        for field in ('unavailable', 'observation_unavailable'):
            intervals = station.get(field, [])
            if not isinstance(intervals, list):
                raise PlannerError('NETWORK_AVAILABILITY_INVALID', 'Нужен список интервалов', field=field)
            for pair in intervals:
                if (not isinstance(pair, (list, tuple)) or len(pair) != 2
                        or any(type(x) not in (int, float) or not math.isfinite(x) for x in pair) or pair[0] >= pair[1]):
                    raise PlannerError('NETWORK_AVAILABILITY_INVALID', 'Нужны интервалы [начало, конец) в SI-секундах', field=field)
                a, b = max(begin_s, pair[0]), min(end_s, pair[1])
                if a < b and key in enabled:
                    events[a].append((key, 1)); events[b].append((key, -1))
    available_count = len(enabled)
    low, high, zero = available_count, 0, False
    bottleneck_s = insufficient_s = 0.
    intervals = []
    boundaries = sorted(events)
    for a, b in zip(boundaries, boundaries[1:]):
        # События в общей границе применяются вместе: интервалы полуоткрытые.
        for key, delta in events[a]:
            old = blocked[key]
            blocked[key] += delta
            available_count += int(blocked[key] == 0) - int(old == 0)
        low, high = min(low, available_count), max(high, available_count)
        reserve = available_count - minimum
        zero |= reserve == 0
        if reserve < 1:
            bottleneck_s += b-a
        if reserve < 0:
            insufficient_s += b-a
        if include_intervals:
            if intervals and intervals[-1]['n_available'] == available_count:
                intervals[-1]['end_s'] = b
            else:
                intervals.append({'start_s': a, 'end_s': b, 'n_available': available_count,
                                  'structural_redundancy': reserve})
    result = {'schema': 'antenna-network-availability-1.0', 'interval_s': [begin_s, end_s],
              'minimum_stations_per_science_scan': minimum,
              'station_pool_count': len(stations), 'minimum_available_stations': low, 'maximum_available_stations': high,
              'structural_redundancy': low-minimum, 'maximum_structural_redundancy': high-minimum,
              'structural_zero_redundancy': zero, 'structural_bottleneck': low <= minimum,
              'n_minus_one_count_condition': low > minimum,
              'bottleneck_duration_s': bottleneck_s, 'insufficient_stations_duration_s': insufficient_s,
              'metric_units': {'structural_redundancy': '1', 'minimum_available_stations': '1',
                               'minimum_stations_per_science_scan': '1', 'bottleneck_duration_s': 's',
                               'insufficient_stations_duration_s': 's'},
              'scope': 'Число доступных станций из подключённой конфигурации; без видимости, кинематики и качества ПВЗ'}
    if include_intervals:
        result.update(station_pool_ids=ids, intervals=intervals)
    return result


def attach_network_availability(result, scenario):
    """Добавить номинальную численную границу к любому антенно-сетевому assessment."""
    if scenario.scenario == 'antennaarray':
        report = network_availability(scenario)
        result.update(network_availability=report, structural_redundancy=report['structural_redundancy'])
        result.setdefault('metric_units', {})['structural_redundancy'] = '1'
    return result


def summarize_network_samples(rows):
    """Показать диапазон минимумов реализаций; неизвестное не превращать в ноль.

    Это описательная граница просмотренных конфигураций, не вероятность или CI.
    Полные интервалы каждого draw не накапливаются в памяти ансамбля.
    """
    known = [r['network_availability'] for r in rows if r.get('network_availability') is not None]
    complete = len(known) == len(rows)
    minima = [r['structural_redundancy'] for r in known]
    return {'known_samples': len(known), 'unknown_samples': len(rows)-len(known),
            'sample_minimum_redundancy_range': [min(minima), max(minima)] if minima else None,
            'structural_bottleneck': any(r['structural_bottleneck'] for r in known) if complete else None,
            'structural_zero_redundancy': any(r['structural_zero_redundancy'] for r in known) if complete else None}
