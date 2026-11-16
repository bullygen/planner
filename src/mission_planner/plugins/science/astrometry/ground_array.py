"""КРСДБ §14: каталог наземного массива и его участие в L2/L4.

Это контракт наблюдений КА–Земля, не модель приводов antennaarray и не
ресурсная модель КА. Истинность измерений подтверждает поставщик каталога;
проверка структуры и ссылок на источники не превращает пример в измерение.
"""

import math

from mission_planner.errors import PlannerError
from mission_planner.physics.antenna.antenna import available
from mission_planner.plugins.science.spacecraft.spacecraft_masks import union


def _finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def validate_ground_array(scenario, *, require_sensitivity=True):
    """Проверить явный каталог до геометрии и выделения научных массивов."""
    config = scenario.config
    try:
        if not isinstance(config['array_id'], str) or not config['array_id'].strip():
            raise ValueError('array_id')
        stations = config['stations']
        if not isinstance(stations, list) or not stations:
            raise ValueError('stations')
        ids = set()
        for station in stations:
            sid = station['station_id']
            if not isinstance(sid, str) or not sid.strip() or sid in ids:
                raise ValueError('station_id')
            ids.add(sid)
            position, bands = station['ecef_m'], station['bands']
            sefd = station.get('sefd_jy')
            if (not isinstance(position, list) or len(position) != 3
                    or any(not _finite(x) for x in position) or not any(position)
                    or not isinstance(bands, list) or not bands
                    or any(not isinstance(band, str) or not band for band in bands)
                    or len(set(bands)) != len(bands)):
                raise ValueError('ecef_m/bands')
            # Чистая геометрия не требует измерения чувствительности. Если SEFD
            # всё же задан, проверяем его; неверные данные не игнорируются.
            if (require_sensitivity or sefd is not None) and (not isinstance(sefd, dict)
                    or any(not _finite(sefd.get(band)) or sefd[band] <= 0 for band in bands)):
                raise ValueError('ecef_m/bands/sefd_jy')
            for flag in ('available', 'enabled'):
                if type(station.get(flag, True)) is not bool:
                    raise ValueError(flag)
            for field in ('availability', 'unavailable', 'observation_unavailable'):
                intervals = station[field] if field == 'availability' else station.get(field, [])
                if (not isinstance(intervals, list)
                        or any(not isinstance(pair, (list, tuple)) or len(pair) != 2
                               or any(not _finite(x) for x in pair) or pair[0] >= pair[1] for pair in intervals)):
                    raise ValueError(field)
            if not _finite(station['min_elevation_deg']) or not -90 <= station['min_elevation_deg'] <= 90:
                raise ValueError('min_elevation_deg')
    except (KeyError, TypeError, ValueError, OverflowError) as error:
        raise PlannerError('SVLBI_GROUND_ARRAY_INVALID',
            'Нужны array_id, уникальные станции, ненулевые ECEF в метрах, bands и интервалы availability; '
            'SEFD должен быть положительным, если задан или требуется оценка чувствительности') from error
    if not scenario.sandbox:
        for station in stations:
            evidence = station.get('provenance', {})
            if (not isinstance(evidence, dict) or evidence.get('synthetic') is not False
                    or any(not isinstance(evidence.get(key), str) or not evidence[key].strip()
                           for key in (('coordinates', 'availability', 'sefd', 'bands') if require_sensitivity
                                       else ('coordinates', 'availability', 'bands')))):
                raise PlannerError('SVLBI_GROUND_EVIDENCE_REQUIRED',
                    'Рабочий массив требует источников несинтетических координат, доступности и диапазонов; '
                    'оценка чувствительности дополнительно требует источника SEFD',
                    station_id=station['station_id'])
    return stations


def station_available(station, begin, end):
    """Полный скан лежит в объединении положительных окон и вне запретов.

    Окна полуоткрытые, в SI-секундах от эпохи сценария. Смежные окна
    объединяются, пустой список означает отсутствие времени наблюдений.
    Контракт станции проверяется validate_ground_array перед L2/L4.
    """
    return (station.get('enabled', True) and available(station, begin, end)
            and not any(begin < b and a < end for a, b in station.get('observation_unavailable', []))
            and any(a <= begin < end <= b for a, b in union(station['availability'])))


def supports_band(station, band, *, require_sensitivity=True):
    """SEFD другого режима не расширяет явно объявленный список диапазонов."""
    return band in station['bands'] and (not require_sensitivity or band in station['sefd_jy'])
