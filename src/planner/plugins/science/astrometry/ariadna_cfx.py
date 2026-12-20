"""Shared CFX serialization for Earth-Earth and space-Earth ARIADNA calls.

Only input metadata and time conversion live here. ARIADNA computes all delays.
"""
import math
import re
from astropy.time import Time, TimeDelta
from planner.errors import PlannerError
from planner.ports.schema import finite_number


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


class CfxProgram:
    """Explicit station/source metadata and executed scan intervals."""

    def __init__(self, scenario, actions, configuration, *, station_members=None, space=False, sources=None, ground_stations=None):
        self.epoch = Time(scenario.epoch_utc, scale='utc')
        self.station_names, self.source_names = {}, {}
        actions = list(actions)
        def members(action):
            return action.resources if station_members is None else station_members[action.name]
        stations = {s['station_id']: s for s in scenario.config.get('stations', [])} if ground_stations is None else ground_stations
        sources = sources or {s['source_id']: s for s in scenario.config['sources']}
        selected = sorted({key for action in actions for key in members(action)})
        if (not selected and not space) or any(key not in stations for key in selected):
            raise PlannerError('DELAY_MODEL_CONFIG_INVALID', 'Нужны определённые наземные станции сканов')
        fields = ['[$TLSC]\nname = RASTRON\niam_name = sc\nORB_FILE = execution.scf\n[$end]'] if space else []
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
                    len(xyz) != 3 or any(not finite_number(v)
                    for v in [*xyz, *velocity, parameters['coordinate_epoch_mjd'], parameters['axis_offset_m']]) or
                    parameters['coordinate_epoch_mjd'] <= 1 or parameters['mount'] not in ('AZEL', 'EQUA', 'XYEW', 'XYNS')):
                raise PlannerError('DELAY_MODEL_CONFIG_INVALID', 'Некорректные координаты, эпоха или крепление станции')
            self.station_names[key] = name
            numbers = [*xyz, *velocity, parameters['axis_offset_m'], parameters['coordinate_epoch_mjd']]
            fields.append('[$TLSC]\nname = ' + name + f'\niam_name = s{index}\nTLSC_PAR = ' +
                          ', '.join(format(float(v), '.17g') for v in numbers) + ', ' + parameters['mount'] + '\n[$end]')
        self.station_aliases = {key: f's{index}' for index, key in enumerate(selected)}
        for key in sorted({action.target_id for action in actions}):
            from planner.physics.astrometry.geometry import source_coordinates
            ra, dec = source_coordinates(sources[key])
            name = self.source_names[key] = f'source{len(self.source_names)}'
            fields.append(f'[$SOURCE]\nname = {name}\nRA = {math.degrees(ra):.17g}\nDEC = {math.degrees(dec):.17g}\nEPOCH = 2000\n[$end]')
        days = []
        self.scan_intervals = []
        for action in actions:
            day, utc, stamp, fraction = instant(self.epoch, action.start_s)
            end_day, end_utc, _, _ = instant(self.epoch, action.get_end_s())
            utc_elapsed = (end_day - day) * 86400. + (end_utc - utc) * 86400.
            if not math.isclose(utc_elapsed, action.duration_s, rel_tol=0., abs_tol=1e-6):
                raise PlannerError('DELAY_MODEL_TIME_UNSUPPORTED', 'Разделите научный скан на границе leap second')
            days.extend((day, end_day))
            member_names = [self.station_aliases[key] for key in members(action)]
            if space:
                member_names.insert(0, 'sc')
            member_names = ', '.join(member_names)
            self.scan_intervals.append((action.start_s - fraction, action.duration_s + fraction))
            fields.append(f'[$skan]\nstart = {stamp} , {action.duration_s + fraction:.17g}s\nsource = {self.source_names[action.target_id]}\ntelescopes = {member_names}\n[$end]')
        if not days or max(days) - min(days) > 2:
            raise PlannerError('DELAY_MODEL_CONFIG_INVALID', 'Один научный запрос должен содержать сканы в пределах трёх суток')
        self.cfx = '\n\n'.join(fields) + '\n'
        self.days = days


def eop_window(path, days):
    """Read and validate C04 support for every native epoch, retaining input identity."""
    from pathlib import Path
    from planner.plugins.science.astrometry.ariadna import file_identity
    path = Path(file_identity(path)['path'])
    identity = file_identity(path)
    text = path.read_text().splitlines(keepends=True)
    if file_identity(path) != identity:
        raise PlannerError('DELAY_MODEL_INPUT_CHANGED', 'EOP изменился во время чтения')
    header = text[:14]
    rows = []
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
            rows.append(fields)
    available = {int(float(row[3])) for row in rows}
    if not set(range(min(days) - 3, max(days) + 4)) <= available:
        raise PlannerError('DELAY_MODEL_COVERAGE', 'EOP не покрывает научные сканы и опорные узлы')
    return identity, header, rows
