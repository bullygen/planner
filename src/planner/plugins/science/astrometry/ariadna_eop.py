"""Рассчитать CFX и производные внешней моделью ARIADNA для исполненных сканов сети.

Меняются только объявленные входные EOP. Значения задержки и каждый член
численной производной получаются через Python API внешней библиотеки.
"""

import math
from pathlib import Path
import tempfile

from planner.plugins.science.astrometry.ariadna_cfx import CfxProgram, instant, eop_window

from planner.errors import PlannerError
from planner.plugins.science.astrometry.ariadna import compute_polynomials
from planner.plugins.science.astrometry.ariadna import file_identity
from planner.plugins.science.astrometry.ariadna_inputs import CATALOGUES, input_paths


class AriadnaEopProgram:
    """Один immutable вход полного расчёта; scratch не меняет каталоги пользователя."""

    def __init__(self, scenario, actions, *, artifact_store=None, project_id=None):
        science = scenario.config.get('science', {})
        configuration = science.get('delay_model')
        if not isinstance(configuration, dict) or configuration.get('engine') != 'ariadna':
            raise PlannerError('DELAY_MODEL_REQUIRED', 'Научные задержки требуют явно настроенную полную ARIADNA')
        files = {'file_refs'} if 'file_refs' in configuration else {'ephemeris_path', 'eop_path'}
        required = {'engine', 'stations', 'derivative_steps'} | files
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
        self.paths = input_paths(configuration, store=artifact_store, project_id=project_id)
        self.steps = [steps[key] for key in ('xp_rad', 'yp_rad', 'ut1_s')]
        program = CfxProgram(scenario, actions, configuration)
        self.epoch, self.station_names, self.source_names = program.epoch, program.station_names, program.source_names
        self.station_aliases, self.cfx = program.station_aliases, program.cfx
        days = program.days
        self.eop_path = self.paths['eop']
        self.input_identity, self.header, self.eop_rows = eop_window(self.eop_path, days)
        if 'file_refs' in configuration:
            self.input_identity['path'] = 'sha256:' + self.input_identity['sha256']
        self.provenance = []

    def calculate(self, offsets=(0., 0., 0.)):
        """Сдвиг xp/yp/UT1 в исходных данных; всю физику пересчитывает ARIADNA."""
        if len(offsets) != 3 or not all(math.isfinite(value) for value in offsets):
            raise PlannerError('DELAY_MODEL_CONFIG_INVALID', 'Нужен конечный вектор смещений EOP')
        with tempfile.TemporaryDirectory(prefix='ariadna-eop-') as temporary:
            root = Path(temporary)
            cfx = root / 'execution.cfx'
            cfx.write_text(self.cfx)
            for name in CATALOGUES:
                (root / name).symlink_to(self.paths[name])
            rows = []
            for source in self.eop_rows:
                row = list(source)
                for index, delta in zip((4, 5, 6), (math.degrees(offsets[0]) * 3600., math.degrees(offsets[1]) * 3600., offsets[2]), strict=True):
                    row[index] = format(float(row[index]) + delta, '.17g')
                rows.append(' '.join(row) + '\n')
            eop = root / 'EOPC04.cat'
            eop.write_text(''.join(self.header + rows))
            result = compute_polynomials(cfx_path=cfx, ephemeris_path=self.paths['ephemeris'], eop_path=eop,
                block_s=self.configuration.get('block_s', 60.), degree=self.configuration.get('degree', 5),
                sample_s=self.configuration.get('sample_s', 6.), tropo=True)
            inputs = {key: dict(value) for key, value in result.provenance['inputs'].items()}
            inputs['cfx']['path'] = 'generated:execution.cfx'
            inputs['eop']['path'] = 'generated:EOPC04.cat'
            if 'file_refs' in self.configuration:
                for key in ('ephemeris', *CATALOGUES):
                    inputs[key]['path'] = 'sha256:' + inputs[key]['sha256']
            self.provenance.append({**result.provenance, 'inputs': inputs, 'eop_offsets': list(offsets),
                                    'eop_source': self.input_identity})
            return result

    def delay(self, result, source, station_a, station_b, time_s):
        mjd, utc, _, _ = instant(self.epoch, time_s)
        return result.baseline(self.station_names[station_a], self.station_names[station_b], self.source_names[source],
                               mjd=mjd, utc=utc)['delay_s']
