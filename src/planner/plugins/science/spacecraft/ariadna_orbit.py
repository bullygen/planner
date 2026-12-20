"""Space-Earth ARIADNA input from actual L3 samples, without orbit extrapolation.

The pinned external orbit_interp consumes geocentric celestial XYZ directly,
in km, and derives velocity/acceleration from its position spline. The SCF
records this frame explicitly; no approximate frame rotation is introduced.
"""

from copy import deepcopy
import math
from pathlib import Path
import shutil
import tempfile

import numpy as np
from astropy.time import TimeDelta

from planner.errors import PlannerError
from planner.physics.astrometry.ariadna_sampling import orbit_sampling_offsets
from planner.plugins.science.astrometry.ariadna import compute_polynomials, file_identity
from planner.plugins.science.astrometry.ariadna_cfx import CfxProgram, instant, eop_window
from planner.plugins.science.astrometry.ariadna_inputs import CATALOGUES, input_paths
from planner.ports.schema import finite_number


class AriadnaSpaceProgram:
    """One immutable native calculation for selected executed spacecraft scans."""

    def __init__(self, execution, actions, *, station_members=None, sources=None, configuration=None,
                 artifact_store=None, project_id=None, ground_stations=None):
        scenario = execution.schedule.scenario
        configuration = deepcopy(scenario.config.get('science', {}).get('delay_model')
                                 if configuration is None else configuration)
        if not isinstance(configuration, dict) or configuration.get('engine') != 'ariadna':
            raise PlannerError('DELAY_MODEL_REQUIRED', 'КРСДБ требует явно настроенную полную ARIADNA')
        files = {'file_refs'} if 'file_refs' in configuration else {'ephemeris_path', 'eop_path'}
        required = {'engine', 'stations', 'orbit_frame', 'orbit_max_gap_s'} | files
        if set(configuration) - (required | {'block_s', 'sample_s', 'degree', 'tropo'}) or not required <= set(configuration):
            raise PlannerError('DELAY_MODEL_CONFIG_INVALID', 'Нужны входы ARIADNA, станции, frame и предел шага орбиты')
        block, step = configuration.get('block_s', 60.), configuration.get('sample_s', 6.)
        gap = configuration['orbit_max_gap_s']
        if (configuration['orbit_frame'] != 'GCRS' or
                any(not finite_number(v) or v <= 0 for v in (block, step, gap)) or
                block >= 86400 or not isinstance(configuration['stations'], dict)):
            raise PlannerError('DELAY_MODEL_CONFIG_INVALID', 'Нужны GCRS и положительные шаги орбиты/полиномов')
        actions = list(actions)
        if station_members is None:
            station_members = {action.name: [s['station_id'] for s in scenario.config.get('stations', [])] for action in actions}
        self.program = CfxProgram(scenario, actions, configuration, station_members=station_members,
                                  space=True, sources=sources, ground_stations=ground_stations)
        if any(abs(start - action.start_s) > 1e-7
               for action, (start, duration) in zip(actions, self.program.scan_intervals, strict=True)):
            raise PlannerError('DELAY_MODEL_TIME_UNSUPPORTED',
                'CFX ARIADNA требует целосекундное начало UTC; нельзя менять начало хода часов борта')
        units = getattr(execution, 'telemetry_units', {})
        expected_units = {'time_s': 's', **{f'coord_{axis}': 'km' for axis in 'xyz'},
                          **{f'vel_{axis}': 'km/s' for axis in 'xyz'}}
        if any(units.get(key) != unit for key, unit in expected_units.items()):
            raise PlannerError('DELAY_MODEL_ORBIT_UNITS', 'L3 должен явно объявить s, km и km/s')
        rows = [row for row in execution.telemetry if row.get('table') == 'ephemeris']
        try:
            values = np.asarray([[row['time_s'], *[row[f'coord_{a}'] for a in 'xyz'],
                                  *[row[f'vel_{a}'] for a in 'xyz']] for row in rows], dtype=float)
        except (KeyError, TypeError, ValueError) as error:
            raise PlannerError('DELAY_MODEL_ORBIT_INVALID', 'Нужны полные положения и скорости L3') from error
        if (len(values) < 3 or values.shape != (len(rows), 7) or not np.isfinite(values).all() or
                np.any(np.diff(values[:, 0]) <= 0)):
            raise PlannerError('DELAY_MODEL_ORBIT_INVALID', 'Нужны минимум три конечных упорядоченных состояния L3')
        samples = [(start, *orbit_sampling_offsets(duration, block, step))
                   for start, duration in self.program.scan_intervals]
        first = min(start + left for start, left, _ in samples)
        last = max(start + right for start, _, right in samples)
        pad = -samples[0][1]
        if values[0, 0] > first + 1e-7 or values[-1, 0] < last - 1e-7:
            raise PlannerError('DELAY_MODEL_ORBIT_COVERAGE',
                'L3 должен покрывать сканы и опорные узлы ARIADNA; экстраполяция запрещена',
                required_start_s=first, required_end_s=last,
                available_start_s=float(values[0, 0]), available_end_s=float(values[-1, 0]))
        left = max(0, int(np.searchsorted(values[:, 0], first, side='right')) - 2)
        right = min(len(values), int(np.searchsorted(values[:, 0], last, side='left')) + 2)
        self.states = values[left:right].copy()
        if len(self.states) < 3 or np.any(np.diff(self.states[:, 0]) > gap + 1e-9):
            raise PlannerError('DELAY_MODEL_ORBIT_GAP', 'Промежуток между состояниями превышает явный предел', max_gap_s=gap)
        # ARIADNA uses nominal UTC days; do not conceal a leap in its SCF axis.
        day0, utc0, _, _ = instant(self.program.epoch, float(self.states[0, 0]))
        day1, utc1, _, _ = instant(self.program.epoch, float(self.states[-1, 0]))
        if not math.isclose((day1 - day0) * 86400. + (utc1 - utc0) * 86400.,
                            float(self.states[-1, 0] - self.states[0, 0]), rel_tol=0., abs_tol=1e-6):
            raise PlannerError('DELAY_MODEL_TIME_UNSUPPORTED', 'Орбитальный фрагмент пересекает leap second')
        self.paths = input_paths(configuration, store=artifact_store, project_id=project_id)
        self.eop_identity, _, _ = eop_window(self.paths['eop'], self.program.days)
        self.configuration = configuration
        self.coverage = {'required_start_s': first, 'required_end_s': last, 'padding_s': pad,
                         'actual_start_s': float(self.states[0, 0]), 'actual_end_s': float(self.states[-1, 0]),
                         'samples': len(self.states), 'max_gap_s': gap, 'extrapolation': False}
        self.provenance = None

    def calculate(self):
        """Serialize original L3 states and call the complete external Python module."""
        if file_identity(self.paths['eop']) != self.eop_identity:
            raise PlannerError('DELAY_MODEL_INPUT_CHANGED', 'EOP изменился после подготовки сканов')
        with tempfile.TemporaryDirectory(prefix='ariadna-space-') as temporary:
            root = Path(temporary)
            cfx, orbit = root / 'execution.cfx', root / 'execution.scf'
            cfx.write_text(self.program.cfx)
            with orbit.open('w') as stream:
                stream.write('CCSDS_OEM_VERS = 2.0\nMETA_START\nOBJECT_NAME = RASTRON\n'
                             'CENTER_NAME = EARTH\nREF_FRAME = GCRS\nTIME_SYSTEM = UTC\nMETA_STOP\n')
                for row in self.states:
                    instant(self.program.epoch, float(row[0]))
                    epoch = (self.program.epoch + TimeDelta(float(row[0]), format='sec')).utc
                    epoch.precision = 9
                    stream.write(epoch.isot + ' ' + ' '.join(format(v, '.17g') for v in row[1:]) + '\n')
            eop = self.paths['eop']
            if 'file_refs' in self.configuration:
                # The native API opens companion catalogues beside the resolved EOP file.
                eop = root / 'EOPC04.cat'
                shutil.copyfile(self.paths['eop'], eop)
                for name in CATALOGUES:
                    (root / name).symlink_to(self.paths[name])
            result = compute_polynomials(cfx_path=cfx, orbit_path=orbit,
                ephemeris_path=self.paths['ephemeris'], eop_path=eop,
                block_s=self.configuration.get('block_s', 60.), degree=self.configuration.get('degree', 5),
                sample_s=self.configuration.get('sample_s', 6.), tropo=self.configuration.get('tropo', True))
            inputs = deepcopy(result.provenance['inputs'])
            inputs['cfx']['path'], inputs['orbit']['path'] = 'generated:execution.cfx', 'generated:execution.scf'
            eop_source = dict(self.eop_identity)
            if 'file_refs' in self.configuration:
                for name, ref in self.configuration['file_refs'].items():
                    if inputs[name]['sha256'] != ref['sha256']:
                        raise PlannerError('DELAY_MODEL_INPUT_CHANGED', 'Внешний расчёт использовал другой вход', input=name)
                    inputs[name]['path'] = 'sha256:' + ref['sha256']
                eop_source['path'] = inputs['eop']['path']
            self.provenance = {**result.provenance, 'inputs': inputs, 'orbit_coverage': self.coverage,
                'orbit_source': 'executed_L3_geocentric_celestial_samples', 'orbit_frame': 'GCRS',
                'native_orbit_velocity': 'ARIADNA_position_spline_derivative', 'eop_source': eop_source,
                'space_station_api_name': 'RASTRON'}
            return result

    def baseline(self, result, source_id, station_id, time_s):
        mjd, utc, _, _ = instant(self.program.epoch, time_s)
        return result.baseline(self.program.station_names[station_id], 'RASTRON',
                               self.program.source_names[source_id], mjd=mjd, utc=utc)
