"""SOAP v0.2 OutputInfo: исходные результаты действий для spacecraft/svlbi.

Формат задаёт Integrator::integrate в integrator.cpp; FLAG = isObserved,
ACTUAL_DURATION = sd_time. Это native отчёт, не решение L3 о качестве науки.
В текстовом формате нет единиц FUEL: их задаёт версия native реализации.
Propulsion-поправка APS записывает расход kg; parser не угадывает её наличие.
"""

import math
from pathlib import Path


COLUMNS = ('START_TIME', 'MODE', 'FLAG', 'DURATION', 'ACTUAL_DURATION', 'MOMENTUM', 'FUEL')


def parse_output_info(path):
    """Читать построчно; переменная длина MOMENTUM не привязана к четырём колёсам.

Неизвестные версии, неверные флаги и нечисловые outcomes отвергаются.
Пустая таблица допустима: это отсутствие строк, а не набор нулевых labels.
"""
    from mission_planner.plugins.twin.soap_adapter.outputs import parse_timestamp

    records = []
    with Path(path).open(encoding='utf-8', errors='strict') as stream:
        if tuple(stream.readline().split()) != COLUMNS:
            raise ValueError('output_info.txt: unsupported SOAP action table header')
        for number, line in enumerate(stream, 2):
            fields = line.split()
            if not fields:
                continue
            if len(fields) < 6 or fields[1] not in ('slew', 'stop', 'scan', 'dump') or fields[2] not in ('0', '1'):
                raise ValueError(f'output_info.txt: invalid mode, flag or row width at line {number}')
            timestamp = parse_timestamp(fields[0]).isoformat().replace('+00:00', 'Z')
            values = [float(value) for value in fields[3:]]
            if not all(math.isfinite(value) for value in values) or any(value < 0 for value in values[:2]):
                raise ValueError(f'output_info.txt: invalid numeric outcome at line {number}')
            records.append({'row_index': len(records), 'start_time_utc': timestamp, 'mode': fields[1],
                            'isObserved': fields[2] == '1', 'duration_s': values[0], 'sd_time_s': values[1],
                            'momentum_nms': values[2:-1], 'fuel_raw': values[-1]})
    return {'schema_version': 'soap-action-outcomes-1.0', 'records': records,
            'label_source': {'producer': 'SOAP.OutputInfo', 'artifact': 'output_info',
                'fields': {'start_time_utc': 'START_TIME', 'mode': 'MODE', 'isObserved': 'FLAG',
                           'duration_s': 'DURATION', 'sd_time_s': 'ACTUAL_DURATION',
                           'momentum_nms': 'MOMENTUM', 'fuel_raw': 'FUEL'},
                'units': {'duration_s': 's', 'sd_time_s': 's', 'momentum_nms': 'N m s', 'fuel_raw': None},
                'scope': 'reported_native_values; isObserved_is_not_L3_science_acceptance; fuel_units_require_native_build_provenance'}}
