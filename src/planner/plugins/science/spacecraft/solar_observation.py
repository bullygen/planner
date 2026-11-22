"""Executed exposures -> independent scalar measurements -> solar-event evaluator.

The source light curve is separate from the event catalogue. Random draws are
keyed by acquisition, so downlink changes do not alter the source measurement.
"""

import json
import math
from bisect import bisect_left, bisect_right
from copy import deepcopy
from functools import lru_cache
from pathlib import Path

import numpy as np
from jsonschema import Draft202012Validator
from referencing import Registry

from planner.runtime.registry import engine_spec
from planner.errors import PlannerError
from planner.physics.instrumentation.temporal_measurement import piecewise_exposure_mean
from planner.physics.instrumentation.temporal_measurement import white_noise_mean_sigma
from planner.plugins.science.spacecraft.solar_events import solar_dataset
from planner.plugins.science.spacecraft.solar_events import validate_solar_data
from planner.plugins.science.spacecraft.spacecraft import SingleDishObservationEngine
from planner.plugins.science.spacecraft.spacecraft_delivery import delivery_receipt
from planner.plugins.science.spacecraft.spacecraft_masks import assessment
from planner.plugins.science.spacecraft.spacecraft_masks import duration
from planner.plugins.science.spacecraft.spacecraft_masks import union
from planner.ports.execution_measurements import measured_engine_method
from planner.ports.runtime_budget import memory_budget_bytes
from planner.storage.local_project_store import digest


@lru_cache(maxsize=1)
def observer_schema():
    return json.loads(Path(__file__).with_name('schemas').joinpath('solar-observer-1.0.json').read_text())


def configuration(scenario):
    config = scenario.config.get('science', {}).get('solar')
    try:
        json.dumps(config, allow_nan=False)
        error = next(Draft202012Validator(observer_schema(), registry=Registry()).iter_errors(config), None)
    except (TypeError, ValueError, OverflowError) as error:
        raise PlannerError('SOLAR_OBSERVER_INVALID', 'Нужна конечная JSON конфигурация солнечного прибора') from error
    if error is not None:
        raise PlannerError('SOLAR_OBSERVER_INVALID', 'Неверная конфигурация солнечного прибора',
                           path=list(error.absolute_path), reason=error.message)
    registry = validate_solar_data(config['context'], [])
    freshness=config['context'].get('freshness')
    if freshness and freshness['receiver_id']!=config['source_model']['receiver_id']:
        raise PlannerError('SOLAR_OBSERVER_INVALID','Приёмник часов возраста должен совпадать с получателем измерений')
    if config['context']['start_s'] != 0. or config['context']['end_s'] != scenario.horizon_s:
        raise PlannerError('SOLAR_OBSERVER_INVALID', 'Observer использует полный горизонт сценария от 0 до horizon_s')
    return config, registry


def _value(registry, name, unit, unknown):
    try:
        return registry.get(name).require_value(unit)
    except PlannerError as error:
        if error.code not in ('PARAMETER_NOT_FOUND', 'PARAMETER_VALUE_UNKNOWN', 'PARAMETER_SOURCE_UNKNOWN'):
            raise
        unknown.append({'parameter_id': name, 'reason': error.code})
        return None


class SolarObservationEngine(SingleDishObservationEngine):
    """Scalar calibrated-unit model with an explicit source, noise and receiver."""

    IMPLEMENTATION_FILES = SingleDishObservationEngine.IMPLEMENTATION_FILES | {
        'schema': 'schemas/solar-observer-1.0.json', 'data_schema': 'schemas/solar-event-observations-1.0.json',
        'solar_data': 'solar_events.py', 'mean': '../../../physics/instrumentation/temporal_measurement.py',
        'parameters': '../../parameters.py', 'parameter_schema': '../../parameter-registry-1.0.schema.json',
        'solar_disk':'solar_disk.py', 'solar_time':'../../../physics/astrometry/geometry.py', 'delivery': 'spacecraft_delivery.py', 'fragment_coverage': '../../../physics/data_transport/coverage.py'}
    IMPLEMENTATION_PACKAGES = ('numpy', 'scipy', 'astropy', 'jsonschema')

    def __init__(self):
        self.control_check = None
        self.spec = engine_spec(type(self), 'observation', 'solar_observation',
            physical_source_model=True, instrument_selection=True, standalone_observation=True, observation_assessment=True, hardware_data_masks=True,
            independent_scalar_white_noise=True, receiver_clock_required=True,
            fault_models=['scan_failed', 'calibrator_unavailable', 'target_unavailable', 'ground_station_unavailable'])

    def bind_run_control(self, control):
        self.control_check = control.check

    @measured_engine_method('l4_synthetic_runs')
    def generate(self, execution, seed=42):
        scene = execution.schedule.scenario
        config, registry = configuration(scene)
        context, model = config['context'], config['source_model']
        selection = execution.provenance.get('instrument_selection')
        if selection is not None and selection.get('instrument_id') != context['instrument_id']:
            raise PlannerError('SOLAR_MOUNT_REQUIRED','Контекст наблюдения должен принадлежать выбранному прибору')
        if type(seed) is not int or seed < 0:
            raise PlannerError('SOLAR_OBSERVER_INVALID', 'Seed должен быть неотрицательным целым')
        limit = context.get('memory_budget_bytes', 256 * 1024**2)
        if (budget := memory_budget_bytes()) is not None:
            limit = min(limit, budget)
        estimate = (4096 * (len(execution.executed_actions) + len(execution.schedule.actions) + 1)
                    + 2048 * (len(model['signal_segments']) + len(context['events']) + len(registry.parameters)))
        if estimate > limit:
            raise PlannerError('SCIENCE_MEMORY_BUDGET', 'Solar observer превышает бюджет дополнительных данных', estimated_bytes=estimate, limit_bytes=limit)
        if self.control_check is not None:
            self.control_check()
        unknown = []
        segments = [(row['start_s'], row['end_s'], _value(registry, row['value_parameter'], context['measurement_unit'], unknown))
                    for row in sorted(model['signal_segments'], key=lambda row: row['start_s'])]
        # Validate all source intervals, including those outside the sampled window.
        piecewise_exposure_mean([], segments, control_check=self.control_check)
        starts, ends = [row[0] for row in segments], [row[1] for row in segments]
        sigma_ref = _value(registry, model['noise_sigma_parameter'], context['measurement_unit'], unknown)
        reference = _value(registry, model['noise_reference_exposure_parameter'], 's', unknown)
        if sigma_ref is not None and sigma_ref < 0 or reference is not None and reference <= 0:
            raise PlannerError('SOLAR_OBSERVER_INVALID', 'Noise sigma неотрицательна, reference exposure положительна')
        exposure = super().generate(execution, seed=seed)
        actions = {action.name: action for action in execution.executed_actions}
        goals = {goal.name: goal for goal in execution.schedule.goals.get_items()}
        measurements, diagnostics, acquired = [], [], {}
        source = 'execution:' + execution.name + ':' + exposure.schedule_hash
        eligible = set(self.exposure_actions(execution.schedule))
        selected = [action.name for action in execution.schedule.actions if action.name in eligible
                    and action.target_id == model['target_id'] and model['band'] in action.parameters.get('bands', [])]
        disk = None
        if 'disk_geometry' in model:
            from planner.plugins.science.spacecraft.solar_disk import SolarDiskTrace
            if model['disk_geometry']['instrument_id']!=context['instrument_id']:
                raise PlannerError('SOLAR_MOUNT_REQUIRED','Геометрия должна принадлежать выбранному солнечному прибору')
            disk = SolarDiskTrace(execution,model['disk_geometry'])
        for row in exposure.records:
            if self.control_check is not None:
                self.control_check()
            action = actions[row['observation_id']]
            bands = [band for band in row['bands'] if band['band'] == model['band']]
            if action.target_id != model['target_id'] or not bands:
                continue
            intervals = union(bands[0]['intervals_s'])
            seconds = duration(intervals)
            usable = seconds > 0 and (goals[action.goal_id].parameters.get('partial_science_allowed', False)
                                     or seconds >= goals[action.goal_id].duration_s)
            if disk is not None and context['instrument_id'] not in action.parameters.get('instrument_ids',[]):
                raise PlannerError('SOLAR_MOUNT_REQUIRED','Экспозиция должна принадлежать заявленному датчику')
            geometry = disk.assessment(intervals) if disk is not None else None
            if geometry is not None:
                usable = usable and geometry['status']=='VISIBLE'
            relevant = segments[bisect_right(ends, intervals[0][0]):bisect_left(starts, intervals[-1][1])] if usable else []
            mean = piecewise_exposure_mean(intervals, relevant, control_check=self.control_check) if usable else None
            sigma = white_noise_mean_sigma(sigma_ref, reference, seconds) if usable and sigma_ref is not None and reference is not None else None
            identity = {'seed': seed, 'instrument_id': context['instrument_id'], 'epoch_utc': scene.epoch_utc,
                        'target_id': action.target_id, 'band': model['band'], 'goal_id': action.goal_id,
                        'start_s': action.start_s, 'end_s': action.get_end_s()}
            key = digest(identity)
            signal = None
            if mean is not None and sigma is not None:
                generator = np.random.default_rng(int(key, 16))
                signal = mean + sigma * float(generator.standard_normal())
                if not math.isfinite(signal):
                    raise PlannerError('SOLAR_SIGNAL_RANGE', 'Синтетическое измерение вне конечного диапазона')
            receipt = delivery_receipt(execution, action, model['band'], receiver_id=model['receiver_id'])
            arrival_bound = receipt['received_at_s'] if receipt.get('time_is_upper_bound') else None
            if arrival_bound is not None:
                receipt = {**receipt, 'status': 'UNKNOWN', 'received_at_s': None,
                           'reason': 'earliest_arrival_unknown; known_path_bound_available'}
            measurements.append({'measurement_id': action.name, 'intervals_s': intervals or [[action.start_s, action.get_end_s()]],
                'executed': True, 'usable': usable, 'signal': signal, 'delivery_status': receipt['status'],
                'received_at_s': receipt['received_at_s'], 'source_ref': source + ':' + action.name})
            diagnostics.append({'measurement_id': action.name, 'mean_signal': mean, 'noise_sigma': sigma,
                'usable_exposure_s': seconds, 'random_key': key, 'delivery_reason': receipt['reason'],
                **({'known_received_by_s': arrival_bound} if arrival_bound is not None else {}),
                **({'disk_visibility':geometry} if geometry is not None else {}),
                'signal_status': 'UNKNOWN' if geometry and geometry['status']=='UNKNOWN' else 'KNOWN' if signal is not None else 'UNUSABLE' if not usable else 'UNKNOWN'})
            acquired[action.name] = intervals if usable and signal is not None else []
        saved_context = deepcopy(context)
        saved_context['observation_history_complete'] = (context['observation_history_complete'] and execution.success
            and all(row.get('disk_visibility',{}).get('status')!='UNKNOWN' for row in diagnostics))
        dataset = solar_dataset(scene, context=saved_context, measurements=measurements,
            schedule_hash=exposure.schedule_hash, source_ref=model['source_ref'], source_kind='synthetic')
        dataset.name = 'solar-data-' + execution.name
        dataset.fidelity = 'synthetic_scalar_lightcurve'
        usable = assessment(execution.schedule, selected, acquired)
        if any(row['signal_status'] == 'UNKNOWN' for row in diagnostics) or not saved_context['observation_history_complete']:
            usable['success'] = None
        dataset.provenance.update(engine=self.spec.clone(), seed=seed, parameter_registry_hash=registry.content_hash,
            configuration_hash=digest(config), unknown_parameters=unknown, observation_assessment=usable,
            measurement_diagnostics=diagnostics, demonstration=True, source_model=model['kind'],
            model_assumptions=model['assumptions'], receiver_id=model['receiver_id'],
            noise_assumptions='independent white Gaussian exposure means; sigma scales as sqrt(reference_exposure/exposure)',
            delivery_scope='whole action/band product from FIFO; no receiver processing hidden in transport delay')
        return dataset
