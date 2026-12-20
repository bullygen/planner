"""Рассчитать CFX и производные внешней моделью ARIADNA для исполненных сканов сети.

Меняются только объявленные входные EOP. Значения задержки и каждый член
численной производной получаются через Python API внешней библиотеки.
"""

import math

from planner.plugins.science.astrometry.ariadna_cfx import CfxProgram, instant, eop_window

from planner.errors import PlannerError
from planner.plugins.science.astrometry.ariadna import calculate_program
from planner.plugins.science.astrometry.ariadna_inputs import input_paths, valid_fields
from planner.ports.schema import finite_number


class AriadnaEopProgram(CfxProgram):
    """Один immutable вход полного расчёта; scratch не меняет каталоги пользователя."""

    def __init__(self, scenario, actions, *, artifact_store=None, project_id=None):
        science = scenario.config.get('science', {})
        configuration = science.get('delay_model')
        if not isinstance(configuration, dict) or configuration.get('engine') != 'ariadna':
            raise PlannerError('DELAY_MODEL_REQUIRED', 'Научные задержки требуют явно настроенную полную ARIADNA')
        if not valid_fields(configuration, 'derivative_steps'):
            raise PlannerError('DELAY_MODEL_CONFIG_INVALID', 'Нужны входы, станции и шаги производных ARIADNA')
        if not isinstance(configuration['stations'], dict):
            raise PlannerError('DELAY_MODEL_CONFIG_INVALID', 'Нужен словарь CFX параметров станций')
        steps = configuration['derivative_steps']
        if (not isinstance(steps, dict) or set(steps) != {'xp_rad', 'yp_rad', 'ut1_s'} or
                any(not finite_number(v) or v <= 0 for v in steps.values())):
            raise PlannerError('DELAY_MODEL_CONFIG_INVALID', 'Задайте положительные шаги xp_rad, yp_rad, ut1_s')
        self.configuration = configuration
        self.paths = input_paths(configuration, store=artifact_store, project_id=project_id)
        self.steps = [steps[key] for key in ('xp_rad', 'yp_rad', 'ut1_s')]
        super().__init__(scenario, actions, configuration)
        self.eop_path = self.paths['eop']
        self.input_identity, self.header, self.eop_rows = eop_window(self.eop_path, self.days)
        if 'file_refs' in configuration:
            self.input_identity['path'] = 'sha256:' + self.input_identity['sha256']
        self.provenance = []

    def calculate(self, offsets=(0., 0., 0.)):
        """Сдвиг xp/yp/UT1 в исходных данных; всю физику пересчитывает ARIADNA."""
        if len(offsets) != 3 or not all(math.isfinite(value) for value in offsets):
            raise PlannerError('DELAY_MODEL_CONFIG_INVALID', 'Нужен конечный вектор смещений EOP')
        shifts = (math.degrees(offsets[0]) * 3600., math.degrees(offsets[1]) * 3600., offsets[2])
        rows = list(self.header)
        for source in self.eop_rows:
            row = list(source)
            for index, delta in enumerate(shifts, 4):
                row[index] = format(float(row[index]) + delta, '.17g')
            rows.append(' '.join(row) + '\n')
        result, inputs = calculate_program(self.cfx, self.configuration, self.paths, eop_rows=rows)
        self.provenance.append({**result.provenance, 'inputs': inputs, 'eop_offsets': list(offsets),
                                'eop_source': self.input_identity})
        return result

    def delay(self, result, source, station_a, station_b, time_s):
        mjd, utc, _, _ = instant(self.epoch, time_s)
        return result.baseline(self.station_names[station_a], self.station_names[station_b], self.source_names[source],
                               mjd=mjd, utc=utc)['delay_s']
