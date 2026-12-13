"""L4 КРСДБ §21: отдельный geometry-only UV/beam proxy, без изображения и SEFD.

PSF — нормированная обратная Fourier сумма sampling с заданными весами:
https://www.cv.nrao.edu/~abridle/deconvol/node3.html
W-term: https://www.aoc.nrao.edu/events/synthesis/2022/slides/Geometry-2022.pdf
Равные веса samples не называются uniform uv-cell weighting и не означают
известную чувствительность. Для синтетического изображения выбирают другой L4.
"""

import math

import numpy as np

from planner.runtime.engines.implementation import engine_spec
from planner.domain import ScienceEvaluation, SyntheticDataset
from planner.domain.plans import schedule_hash
from planner.errors import PlannerError
from planner.plugins.science.spacecraft import spacecraft_masks as masks
from planner.plugins.science.label_sources import declare
from planner.plugins.science.svlbi import VisibilityObservationEngine, observation_geometry, validate_spectral_configuration
from planner.plugins.science.svlbi_records import RECORD_SCHEMA, RECORD_UNITS, validate_observation_record


def geometry_configuration(config):
    """Проверить явную сетку и бюджет до NumPy allocations или чтения орбиты."""
    settings = config.get('science', {}).get('geometry')
    try:
        if not isinstance(settings, dict) or not isinstance(settings['source_id'], str) or not settings['source_id']:
            raise ValueError('source_id')
        step = settings['sample_interval_s']
        if type(step) not in (int, float) or not math.isfinite(step) or step <= 0:
            raise ValueError('sample_interval_s')
        if type(settings['max_samples']) is not int or settings['max_samples'] < 1:
            raise ValueError('max_samples')
        grid = settings['beam_grid']
        shape, pixel, limit = grid['shape'], grid['pixel_direction_cosine'], grid['max_pixels']
        if (not isinstance(shape, list) or len(shape) != 2
                or any(type(n) is not int or n < 3 or n % 2 != 1 for n in shape)
                or type(limit) is not int or limit < 1 or math.prod(shape) > limit
                or type(pixel) not in (int, float) or not math.isfinite(pixel) or pixel <= 0
                or sum(((n - 1) * pixel / 2)**2 for n in shape) >= 1
                or settings['beam_weighting'] != 'equal_samples'):
            raise ValueError('beam_grid/beam_weighting')
    except (KeyError, TypeError, ValueError, OverflowError) as error:
        raise PlannerError('SVLBI_GEOMETRY_INVALID',
            'Нужны source_id, положительные sample_interval_s/max_samples, нечётная beam_grid в пределах max_pixels и beam_weighting=equal_samples') from error
    return settings


def dirty_beam(uvw, grid):
    """Единичный источник в phase centre: Re Σexp(2πi b·s)/N с w-term.

    Центр нормирован к 1. Сопряжённые базы учтены real/cosine; они не являются
    новыми наблюдениями. Память O(N+pixels), матрица N×pixels не создаётся.
    """
    shape, pixel = grid['shape'], grid['pixel_direction_cosine']
    y, x = np.indices(shape, dtype=float)
    l, m = (x - (shape[1] - 1) / 2) * pixel, (y - (shape[0] - 1) / 2) * pixel
    radius = l*l + m*m
    n_minus_one = -radius / (1 + np.sqrt(1 - radius))
    beam = np.zeros(shape)
    for u, v, w in uvw:
        beam += np.cos(2 * math.pi * (u*l + v*m + w*n_minus_one))
    return beam / len(uvw)


class GeometryObservationEngine(VisibilityObservationEngine):
    """Сетка исполненных КА–Земля проекций; calibration/loss masks общие с L4 image."""

    IMPLEMENTATION_FILES = {**VisibilityObservationEngine.IMPLEMENTATION_FILES,
                            'visibility_geometry': 'svlbi.py', 'record_contract': 'svlbi_records.py'}

    def __init__(self, *, artifact_store=None, project_id=None):
        self.artifact_store, self.project_id = artifact_store, project_id
        self.spec = engine_spec(type(self), 'observation', 'uv_geometry', configuration_units=True,
            observation_assessment=True, geometry_only=True, hardware_data_masks=True,
            fault_models=[*masks.KINDS, 'ground_station_unavailable'])

    def exposure_actions(self, schedule):
        """Выбирать science scans заданной цели без обязательной sky model."""
        source = geometry_configuration(schedule.scenario.config)['source_id']
        return [a.name for a in schedule.actions if a.kind == 'science_scan' and a.target_id == source]

    def generate(self, execution, seed=42):
        """Детерминированная geometry-only запись: visibility/sigma остаются null."""
        scenario = execution.schedule.scenario
        config = geometry_configuration(scenario.config)
        records, _, arrays = observation_geometry(execution, geometry=config, artifact_store=self.artifact_store, project_id=self.project_id)
        selected = self.exposure_actions(execution.schedule)
        intervals = {action.name: masks.intersect(
            masks.union((r['start_s'], r['end_s']) for r in records if r['scan_id'] == action.name and r['band'] == band)
            for band in action.parameters['bands'])
            for action in execution.schedule.actions if action.name in selected}
        return SyntheticDataset(name='uv-' + execution.name, scenario=scenario.clone(),
            schedule_hash=schedule_hash(execution.schedule), records=records, arrays=arrays, fidelity='geometry_only',
            provenance={'engine': self.spec.clone(), 'delay_model': arrays.pop('delay_model_provenance'), 'records_schema': RECORD_SCHEMA, 'record_units': dict(RECORD_UNITS),
                'sampling': {'location': 'interval_midpoint', 'maximum_interval_s': config['sample_interval_s'],
                             'time_bandwidth_smearing': 'not_modeled'},
                'calibration_scope': 'executed_service_and_calibration_same_station; no_flux_snr_quality_claim',
                'ground_array': {'array_id': scenario.config['array_id'],
                                 'station_ids': [s['station_id'] for s in scenario.config['stations']]},
                'observation_assessment': masks.assessment(execution.schedule, selected, intervals)})


class GeometryScienceEngine:
    """UV и point-source response без sky/noise/Fisher/reconstruction claims."""

    SCENARIOS = ('svlbi',)
    IMPLEMENTATION_FILES = {**GeometryObservationEngine.IMPLEMENTATION_FILES, 'label_sources': 'label_sources.py'}
    configuration_unit = VisibilityObservationEngine.configuration_unit
    METRIC_UNITS = {key: '1' for key in ('observations', 'min_projected_baseline_lambda', 'max_projected_baseline_lambda')}

    def __init__(self):
        self.spec = engine_spec(type(self), 'science', 'uv_beam', configuration_units=True, geometry_only=True, beam_proxy=True)

    def infer(self, data):
        """Результат помечен fast_estimate; переключение fidelity не создаёт научную метку."""
        if data.fidelity != 'geometry_only':
            raise PlannerError('SCIENCE_PROFILE_MISMATCH', 'uv_beam принимает только geometry_only')
        settings = geometry_configuration(data.scenario.config)
        from planner.plugins.science.astrometry.ground_array import validate_ground_array
        validate_ground_array(data.scenario, require_sensitivity=False)
        validate_spectral_configuration(data.scenario.config, geometry_only=True)
        coordinates = np.asarray(data.arrays.get('uvw_lambda', []), dtype=float)
        if len(data.records) > settings['max_samples'] or (data.records and (
                coordinates.shape != (len(data.records), 3) or not np.isfinite(coordinates).all())) or (not data.records and coordinates.size):
            raise PlannerError('SVLBI_GEOMETRY_INVALID', 'Неверный размер/состав сохранённых UV или превышен бюджет')
        for row, coordinate in zip(data.records, coordinates):
            validate_observation_record(row)
            if row['level'] != 'geometry_only' or not row['usable'] or list(coordinate) != [row[key] for key in ('u_lambda','v_lambda','w_lambda')]:
                raise PlannerError('SVLBI_GEOMETRY_INVALID', 'UV arrays не совпадают с пригодными geometry-only records')
        metrics = {'observations': len(data.records), 'min_projected_baseline_lambda': None, 'max_projected_baseline_lambda': None}
        inference = {'uv_lambda': coordinates[:, :2].tolist() if data.records else [],
                     'beam_weighting': settings['beam_weighting'], 'beam_grid': dict(settings['beam_grid']),
                     'beam_model': 'monochromatic_midpoints_equal_weights_phase_centre_point_source'}
        if data.records:
            projected = np.hypot(coordinates[:, 0], coordinates[:, 1])
            metrics.update(min_projected_baseline_lambda=float(projected.min()), max_projected_baseline_lambda=float(projected.max()))
            inference['dirty_beam'] = dirty_beam(coordinates, settings['beam_grid']).tolist()
        result = ScienceEvaluation(name='beam-' + data.name, fidelity='geometry_only', metrics=metrics,
            metric_units=dict(self.METRIC_UNITS), inference=inference, provenance={'engine': self.spec.clone()},
            applicability=['Геометрический proxy; нет SEFD/noise, изображения, SNR или image fidelity',
                           'Равные веса samples; это не uniform uv-cell weighting и не измеренные thermal weights',
                           'Точечный источник в phase centre; нет усреднения по времени/полосе или primary beam'])
        return declare(result, data, producer='svlbi.uv_geometry', kind='fast_estimate', quality=('dirty_beam',))
