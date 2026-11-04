"""Antennaarray: исполненные сканы -> CFX и производные полной внешней ARIADNA.

Меняются только объявленные входные EOP. Значения задержки и каждый член
численной производной получаются через Python API внешней библиотеки.
"""

import math
from pathlib import Path
import re
import tempfile

from astropy.time import Time, TimeDelta

from mission_planner.errors import PlannerError
from mission_planner.plugins.science.ariadna import compute_polynomials, file_identity


def instant(epoch, offset):
    value = (epoch + TimeDelta(offset, format='sec')).utc
    parts = value.ymdhms
    if parts.second >= 60:
        raise PlannerError('DELAY_MODEL_TIME_UNSUPPORTED', 'CFX API не различает отсчёт leap second')
    day = Time(f'{parts.year:04d}-{parts.month:02d}-{parts.day:02d}T00:00:00', scale='utc')
    mjd = int(round(day.mjd))
    seconds = parts.hour * 3600 + parts.minute * 60 + float(parts.second)
    stamp = f'{parts.day:02d}d{parts.month:02d}m{parts.year:04d}y{parts.hour:02d}h{parts.minute:02d}m{int(parts.second):02d}s'
    return mjd, seconds / 86400., stamp, seconds - math.floor(seconds)


class AriadnaEopProgram:
    """Один immutable вход полного расчёта; scratch не меняет каталоги пользователя."""

    def __init__(self, scenario, actions):
        science = scenario.config.get('science', {})
        configuration = science.get('delay_model')
        if not isinstance(configuration, dict) or configuration.get('engine') != 'ariadna':
            raise PlannerError('DELAY_MODEL_REQUIRED', 'Научные задержки требуют явно настроенную полную ARIADNA')
        required = {'engine', 'ephemeris_path', 'eop_path', 'stations', 'derivative_steps'}
        allowed = required | {'block_s', 'degree', 'sample_s'}
        if set(configuration) - allowed or not required <= set(configuration):
            raise PlannerError('DELAY_MODEL_CONFIG_INVALID', 'Нужны входы, станции и шаги производных ARIADNA')
        if not isinstance(configuration['stations'], dict):
            raise PlannerError('DELAY_MODEL_CONFIG_INVALID', 'Нужен словарь CFX параметров станций')
        steps = configuration['derivative_steps']
        if (not isinstance(steps, dict) or set(steps) != {'xp_rad', 'yp_rad', 'ut1_s'} or
                any(type(v) not in (float, int) or not math.isfinite(v) or v <= 0 for v in steps.values())):
            raise PlannerError('DELAY_MODEL_CONFIG_INVALID', 'Задайте положительные шаги xp_rad, yp_rad, ut1_s')
        self.configuration = configuration
        self.steps = [steps[key] for key in ('xp_rad', 'yp_rad', 'ut1_s')]
        self.epoch = Time(scenario.epoch_utc, scale='utc')
        self.station_names, self.source_names = {}, {}
        stations = {s['station_id']: s for s in scenario.config['stations']}
        sources = {s['source_id']: s for s in scenario.config['sources']}
        selected = sorted({key for action in actions for key in action.resources})
        fields = []
        for index, key in enumerate(selected):
            parameters = configuration['stations'].get(key, {})
            mandatory = {'name', 'velocity_m_per_year', 'coordinate_epoch_mjd', 'axis_offset_m', 'mount'}
            if not isinstance(parameters, dict) or set(parameters) != mandatory:
                raise PlannerError('DELAY_MODEL_CONFIG_INVALID', 'Нужны полные CFX параметры станции', station=key)
            name = parameters['name']
            if (not isinstance(name, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,16}', name) or
                    name.upper() == 'RASTRON' or name in self.station_names.values()):
                raise PlannerError('DELAY_MODEL_CONFIG_INVALID', 'Нужны уникальные имена наземных станций из каталога')
            xyz, velocity = stations[key]['ecef_m'], parameters['velocity_m_per_year']
            if (not isinstance(velocity, list) or len(velocity) != 3 or
                    len(xyz) != 3 or any(type(v) not in (int, float) or not math.isfinite(v)
                    for v in [*xyz, *velocity, parameters['coordinate_epoch_mjd'], parameters['axis_offset_m']]) or
                    parameters['coordinate_epoch_mjd'] <= 1 or parameters['mount'] not in ('AZEL', 'EQUA', 'XYEW', 'XYNS')):
                raise PlannerError('DELAY_MODEL_CONFIG_INVALID', 'Некорректные координаты, эпоха или крепление станции')
            self.station_names[key] = name
            numbers = [*xyz, *velocity, parameters['axis_offset_m'], parameters['coordinate_epoch_mjd']]
            fields.append('[$TLSC]\nname = ' + name + f'\niam_name = s{index}\nTLSC_PAR = ' +
                          ', '.join(format(float(v), '.17g') for v in numbers) + ', ' + parameters['mount'] + '\n[$end]')
        self.station_aliases = {key: f's{index}' for index, key in enumerate(selected)}
        for key in sorted({action.target_id for action in actions}):
            from mission_planner.physics.geometry import source_coordinates
            ra, dec = source_coordinates(sources[key])
            name = self.source_names[key] = f'source{len(self.source_names)}'
            fields.append(f'[$SOURCE]\nname = {name}\nRA = {math.degrees(ra):.17g}\nDEC = {math.degrees(dec):.17g}\nEPOCH = 2000\n[$end]')
        days = []
        for action in actions:
            day, utc, stamp, fraction = instant(self.epoch, action.start_s)
            end_day, end_utc, _, _ = instant(self.epoch, action.get_end_s())
            utc_elapsed = (end_day - day) * 86400. + (end_utc - utc) * 86400.
            if not math.isclose(utc_elapsed, action.duration_s, rel_tol=0., abs_tol=1e-6):
                raise PlannerError('DELAY_MODEL_TIME_UNSUPPORTED', 'Разделите научный скан на границе leap second')
            days.extend((day, end_day))
            members = ', '.join(self.station_aliases[key] for key in action.resources)
            fields.append(f'[$skan]\nstart = {stamp} , {action.duration_s + fraction:.17g}s\nsource = {self.source_names[action.target_id]}\ntelescopes = {members}\n[$end]')
        if not days or max(days) - min(days) > 2:
            raise PlannerError('DELAY_MODEL_CONFIG_INVALID', 'Один научный запрос должен содержать сканы в пределах трёх суток')
        self.cfx = '\n\n'.join(fields) + '\n'
        self.eop_path = Path(configuration['eop_path']).expanduser().resolve(strict=True)
        self.input_identity = file_identity(self.eop_path)
        text = self.eop_path.read_text().splitlines(keepends=True)
        if file_identity(self.eop_path) != self.input_identity:
            raise PlannerError('DELAY_MODEL_INPUT_CHANGED', 'EOP изменился во время чтения')
        self.header = text[:14]
        self.eop_rows = []
        for line in text[14:]:
            fields = line.split()
            if not fields:
                continue
            if len(fields) != 16:
                raise PlannerError('DELAY_MODEL_INPUT_INVALID', 'Нужен EOP C04 с 16 колонками')
            values = [float(value) for value in fields]
            if not all(math.isfinite(value) for value in values):
                raise PlannerError('DELAY_MODEL_INPUT_INVALID', 'EOP содержит неконечные числа')
            if min(days) - 4 <= values[3] <= max(days) + 4:
                self.eop_rows.append(fields)
        available = {int(float(row[3])) for row in self.eop_rows}
        if not set(range(min(days) - 3, max(days) + 4)) <= available:
            raise PlannerError('DELAY_MODEL_COVERAGE', 'EOP не покрывает научные сканы и опорные узлы')
        self.provenance = []

    def calculate(self, offsets=(0., 0., 0.)):
        """Сдвиг xp/yp/UT1 в исходных данных; всю физику пересчитывает ARIADNA."""
        if len(offsets) != 3 or not all(math.isfinite(value) for value in offsets):
            raise PlannerError('DELAY_MODEL_CONFIG_INVALID', 'Нужен конечный вектор смещений EOP')
        with tempfile.TemporaryDirectory(prefix='ariadna-eop-') as temporary:
            root = Path(temporary)
            cfx = root / 'execution.cfx'
            cfx.write_text(self.cfx)
            for name in ('VLBI_ocload_40.cat', 'VLBI_atmload4_12.cat', 'antenna-info.cat'):
                (root / name).symlink_to(self.eop_path.parent / name)
            rows = []
            for source in self.eop_rows:
                row = list(source)
                for index, delta in zip((4, 5, 6), (math.degrees(offsets[0]) * 3600., math.degrees(offsets[1]) * 3600., offsets[2]), strict=True):
                    row[index] = format(float(row[index]) + delta, '.17g')
                rows.append(' '.join(row) + '\n')
            eop = root / 'EOPC04.cat'
            eop.write_text(''.join(self.header + rows))
            result = compute_polynomials(cfx_path=cfx, ephemeris_path=self.configuration['ephemeris_path'], eop_path=eop,
                block_s=self.configuration.get('block_s', 60.), degree=self.configuration.get('degree', 5),
                sample_s=self.configuration.get('sample_s', 6.), tropo=True)
            inputs = {key: dict(value) for key, value in result.provenance['inputs'].items()}
            inputs['cfx']['path'] = 'generated:execution.cfx'
            inputs['eop']['path'] = 'generated:EOPC04.cat'
            self.provenance.append({**result.provenance, 'inputs': inputs, 'eop_offsets': list(offsets),
                                    'eop_source': self.input_identity})
            return result

    def delay(self, result, source, station_a, station_b, time_s):
        mjd, utc, _, _ = instant(self.epoch, time_s)
        return result.baseline(self.station_names[station_a], self.station_names[station_b], self.source_names[source],
                               mjd=mjd, utc=utc)['delay_s']
