"""Solar-event L4: calibrated scalar threshold, coverage, matching and delivery.

The detector sees measurements and a frozen instrument response, never truth
labels. Truth intervals are used afterwards for one-to-one temporal matching.
This model is not a trained flare/image classifier or a flight calibration.
"""

import json
import math
from collections import Counter
from copy import deepcopy
from functools import lru_cache
from pathlib import Path
from typing import get_args

import numpy as np
from jsonschema import Draft202012Validator
from referencing import Registry
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import maximum_bipartite_matching

from planner.runtime.registry import engine_spec
from planner.domain import ScienceEvaluation, SyntheticDataset
from planner.errors import PlannerError
from planner.physics.units import physical_unit
from planner.plugins.parameters import ParameterRegistry, SourceKind
from planner.plugins.science.label_sources import declare
from planner.plugins.science.spacecraft.spacecraft_masks import duration
from planner.plugins.science.spacecraft.spacecraft_masks import union
from planner.ports.runtime_budget import memory_budget_bytes
from planner.storage.local_project_store import digest

FORMAT = 'solar-event-observations-1.0'
UNITS = {'events': '1', 'structurally_covered_events': '1', 'structural_coverage_fraction': '1',
    'known_detections': '1', 'known_matched_events': '1', 'science_detectable_fraction': '1', 'detection_precision': '1',
    'false_positive_detections': '1', 'delivered_event_fraction': '1', 'mean_first_delivered_detection_delay_s': 's',
    'maximum_first_delivered_detection_delay_s': 's', 'censored_events': '1', 'unknown_measurements': '1'}


@lru_cache(maxsize=1)
def _schema():
    return json.loads(Path(__file__).with_name('schemas').joinpath(FORMAT + '.json').read_text())


def validate_solar_data(context, measurements):
    try:
        json.dumps({'context': context, 'measurements': measurements}, allow_nan=False)
        error = next(Draft202012Validator(_schema(), registry=Registry()).iter_errors(
            {'context': context, 'measurements': measurements}), None)
    except (ValueError, TypeError, OverflowError) as error:
        raise PlannerError('SOLAR_DATA_INVALID', 'Нужны конечные JSON данные') from error
    if error is not None:
        raise PlannerError('SOLAR_DATA_INVALID', 'Неверный формат solar observations', path=list(error.absolute_path), reason=error.message)
    physical_unit(context['measurement_unit'])
    if context['end_s'] <= context['start_s'] or not math.isfinite(context['end_s'] - context['start_s']):
        raise PlannerError('SOLAR_DATA_INVALID', 'Нужен положительный интервал анализа')
    identifiers = [row['event_id'] for row in context['events']]
    if len(identifiers) != len(set(identifiers)) or any(row['end_s'] <= row['start_s'] for row in context['events']):
        raise PlannerError('SOLAR_DATA_INVALID', 'Нужны уникальные события положительной длительности')
    identifiers = [row['measurement_id'] for row in measurements]
    if len(identifiers) != len(set(identifiers)):
        raise PlannerError('SOLAR_DATA_INVALID', 'Повтор измерения не является независимым наблюдением')
    for row in measurements:
        if (any(end <= start or start < context['start_s'] or end > context['end_s'] for start, end in row['intervals_s'])
                or not row['executed'] and row['signal'] is not None
                or row['received_at_s'] is not None and (row['delivery_status'] != 'DELIVERED'
                    or row['received_at_s'] < max(end for _, end in row['intervals_s']))):
            raise PlannerError('SOLAR_DATA_INVALID', 'Неверное исполнение, интервал или причинность поступления')
    return ParameterRegistry.from_dict(context['parameter_registry'])


def solar_dataset(scenario, *, context, measurements, schedule_hash, source_ref, source_kind):
    validate_solar_data(context, measurements)
    if not isinstance(source_ref, str) or not source_ref.strip() or source_kind not in get_args(SourceKind):
        raise PlannerError('SOLAR_SOURCE_INVALID', 'Нужны источник и его вид')
    return SyntheticDataset(name='solar-event-observations', scenario=scenario.clone(), schedule_hash=schedule_hash,
        records=deepcopy(measurements), arrays=deepcopy(context), fidelity='calibrated_scalar_threshold_model',
        provenance={'data_hash': digest({'context': context, 'measurements': measurements}),
                    'source_ref': source_ref, 'source_kind': source_kind, 'hardware_certified': False,
                    'record_units':{'intervals_s':'s','signal':context['measurement_unit'],'received_at_s':'s'}})


def _response(context, registry):
    result, unavailable = {}, []
    for field, unit in [('threshold', context['measurement_unit']), ('minimum_exposure', 's'),
                        ('merge_gap', 's'), ('minimum_match_overlap', 's'), ('processing_delay', 's')]:
        try:
            value = registry.get(context['response'][field + '_parameter']).require_value(unit)
        except PlannerError as error:
            if error.code not in ('PARAMETER_NOT_FOUND', 'PARAMETER_VALUE_UNKNOWN', 'PARAMETER_SOURCE_UNKNOWN'):
                raise
            result[field] = None
            unavailable.append({'parameter': field, 'reason': error.code})
            continue
        if field != 'threshold' and (value < 0 or field == 'minimum_exposure' and value == 0):
            raise PlannerError('SOLAR_RESPONSE_INVALID', 'Временные параметры неотрицательны, exposure положительна')
        result[field] = value
    return result, unavailable


def threshold_detections(measurements, *, threshold, minimum_exposure_s, merge_gap_s):
    """Truth-free scalar detector. Missing signal/calibration is never a negative."""
    positive, unknown = [], []
    for row in measurements:
        if not row['executed'] or row['usable'] is False:
            continue
        if row['usable'] is None or row['signal'] is None or threshold is None or minimum_exposure_s is None or merge_gap_s is None:
            unknown.append(row['measurement_id']); continue
        if duration(row['intervals_s']) >= minimum_exposure_s and row['signal'] >= threshold:
            intervals = union(row['intervals_s'])
            positive.append({'intervals_s': intervals, 'measurement_ids': [row['measurement_id']]})
    positive.sort(key=lambda row: (row['intervals_s'][0][0], row['measurement_ids']))
    detections = []
    for row in positive:
        if detections and row['intervals_s'][0][0] <= detections[-1]['intervals_s'][-1][1] + merge_gap_s:
            detections[-1]['intervals_s'] = union([*detections[-1]['intervals_s'], *row['intervals_s']])
            detections[-1]['measurement_ids'].extend(row['measurement_ids'])
        else:
            detections.append(deepcopy(row))
    return detections, unknown


def _overlap(intervals, event):
    return math.fsum(max(0., min(end, event['end_s']) - max(start, event['start_s'])) for start, end in intervals)


def _matching(events, detections, minimum_overlap, limit, control_check=None):
    """Sparse maximum-cardinality matching; do not count a broad alert twice."""
    reserve = 128 * (len(events) + len(detections) + 1)
    if reserve > limit:
        raise PlannerError('SCIENCE_MEMORY_BUDGET', 'Недостаточно памяти для event matching')
    rows, columns = [], []
    for i, detection in enumerate(detections):
        if control_check is not None:
            control_check()
        for j, event in enumerate(events):
            overlap = _overlap(detection['intervals_s'], event)
            if overlap > 0 and overlap >= minimum_overlap:
                if reserve + 96 * (len(rows) + 1) > limit:
                    raise PlannerError('SCIENCE_MEMORY_BUDGET', 'Event matching превышает бюджет sparse edges')
                rows.append(i); columns.append(j)
    graph = csr_matrix((np.ones(len(rows), dtype=np.int8), (rows, columns)), shape=(len(detections), len(events)))
    mapping = maximum_bipartite_matching(graph, perm_type='column')
    return [(index, int(event)) for index, event in enumerate(mapping) if event >= 0], list(zip(rows, columns, strict=True))


def _availability(row, processing_delay_s, end_s):
    """Receiver processing is a separate declared delay, never an implicit zero."""
    if row['delivery_status'] == 'NOT_DELIVERED':
        return 'NOT_AVAILABLE', None
    received = row['received_at_s']
    if row['delivery_status'] == 'UNKNOWN' or received is None:
        return 'UNKNOWN', None
    if received > end_s:
        return 'NOT_AVAILABLE', None
    if processing_delay_s is None:
        return 'UNKNOWN', None
    available = received + processing_delay_s
    if not math.isfinite(available):
        raise PlannerError('SOLAR_NUMERIC_RANGE', 'Время обработки вне конечного диапазона')
    return ('AVAILABLE' if available <= end_s else 'NOT_AVAILABLE'), available


def _first_compatible_time(event, samples, availability, response, control_check):
    """Earliest available prefix with sufficient observed overlap for this event.

    For one event the predicate is monotone: adding positive intervals can only
    extend/merge components. Binary search avoids replaying all time prefixes.
    A pre-event false alert is not attributed the event's detection timestamp.
    """
    candidates = [row for row in samples if _overlap(row['intervals_s'], event) > 0]
    if any(availability[row['measurement_id']][0] == 'UNKNOWN' for row in candidates):
        return None
    candidates = sorted((row for row in candidates if availability[row['measurement_id']][0] == 'AVAILABLE'),
                        key=lambda row: (availability[row['measurement_id']][1], row['measurement_id']))
    if not candidates:
        return None
    def sufficient(count):
        if control_check is not None:
            control_check()
        groups, _ = threshold_detections(candidates[:count], threshold=response['threshold'],
            minimum_exposure_s=response['minimum_exposure'], merge_gap_s=response['merge_gap'])
        return any((overlap := _overlap(group['intervals_s'], event)) > 0
                   and overlap >= response['minimum_match_overlap'] for group in groups)
    if not sufficient(len(candidates)):
        return None
    low, high = 1, len(candidates)
    while low < high:
        middle = (low + high) // 2
        if sufficient(middle):
            high = middle
        else:
            low = middle + 1
    return availability[candidates[low - 1]['measurement_id']][1]


def solar_summary(context, measurements, *, control_check=None):
    registry = validate_solar_data(context, measurements)
    response, unavailable = _response(context, registry)
    events = [row for row in context['events'] if row['event_class'] == context['event_class']
              and row['start_s'] < context['end_s'] and row['end_s'] > context['start_s']]
    censored = [row['event_id'] for row in events if row['start_s'] < context['start_s'] or row['end_s'] > context['end_s']]
    coverage = union(interval for row in measurements if row['executed'] and row['usable'] is True for interval in row['intervals_s'])
    covered = sum(_overlap(coverage, event) > 0 for event in events)
    threshold = response['threshold'] if context['response']['status'] != 'unknown' else None
    detections, unknown = threshold_detections(measurements, threshold=threshold,
        minimum_exposure_s=response['minimum_exposure'], merge_gap_s=response['merge_gap'])
    by_id = {row['measurement_id']: row for row in measurements}
    for index, detection in enumerate(detections):
        detection['detection_id'] = f'detection-{index}'
    positive_ids = {name for detection in detections for name in detection['measurement_ids']}
    positive_samples = [by_id[name] for name in sorted(positive_ids)]
    availability = {row['measurement_id']: _availability(row, response['processing_delay'], context['end_s'])
                    for row in positive_samples}
    receiver_detections, _ = threshold_detections(
        [row for row in positive_samples if availability[row['measurement_id']][0] == 'AVAILABLE'],
        threshold=threshold, minimum_exposure_s=response['minimum_exposure'], merge_gap_s=response['merge_gap'])
    for index, detection in enumerate(receiver_detections):
        detection['detection_id'] = f'received-detection-{index}'
    limit = context.get('memory_budget_bytes', 256 * 1024**2)
    if type(limit) is not int:
        raise PlannerError('SCIENCE_MEMORY_CONFIG', 'memory_budget_bytes задаётся целым числом')
    if (budget := memory_budget_bytes()) is not None:
        limit = min(limit, budget)
    matching_known = response['minimum_match_overlap'] is not None
    pairs, _ = _matching(events, detections, response['minimum_match_overlap'], limit, control_check) if matching_known else ([], [])
    receiver_pairs, receiver_edges = _matching(events, receiver_detections, response['minimum_match_overlap'], limit, control_check) if matching_known else ([], [])
    response_known = all(response[key] is not None for key in ('threshold', 'minimum_exposure', 'merge_gap', 'minimum_match_overlap'))
    complete = (context['event_catalog_complete'] and context['observation_history_complete'] and not censored
                and not unknown and response_known and context['response']['status'] != 'unknown')
    delivery_unknown = any(state == 'UNKNOWN' for state, _ in availability.values())
    degree = Counter(i for i, _ in receiver_edges)
    event_times, delays = [], []
    for event_index in sorted({j for _, j in receiver_pairs}):
        event = events[event_index]
        ambiguous = any(degree[i] > 1 for i, j in receiver_edges if j == event_index)
        when = None if ambiguous else _first_compatible_time(event, positive_samples, availability, response, control_check)
        event_times.append({'event_id': event['event_id'], 'first_available_s': when,
                            'reason': 'ambiguous_temporal_association' if ambiguous else 'delivery_time_unavailable' if when is None else None})
        if when is not None:
            delays.append(when - event['start_s'])
    timing_unknown = delivery_unknown or any(row['first_available_s'] is None for row in event_times)
    structural_complete = (context['event_catalog_complete'] and context['observation_history_complete'] and not censored
                           and not any(row['executed'] and row['usable'] is None for row in measurements))
    metrics = {'events': len(events), 'structurally_covered_events': covered,
        'structural_coverage_fraction': covered / len(events) if events and structural_complete else None,
        'known_detections': len(detections), 'known_matched_events': len(pairs),
        'science_detectable_fraction': len(pairs) / len(events) if complete and events else None,
        'detection_precision': len(pairs) / len(detections) if complete and detections else None,
        'false_positive_detections': len(detections) - len(pairs) if complete else None,
        'delivered_event_fraction': len(receiver_pairs) / len(events) if complete and events and not delivery_unknown else None,
        'mean_first_delivered_detection_delay_s': math.fsum(value / len(delays) for value in delays) if complete and delays and not timing_unknown else None,
        'maximum_first_delivered_detection_delay_s': max(delays) if complete and delays and not timing_unknown else None,
        'censored_events': len(censored), 'unknown_measurements': len(unknown)}
    age = {}
    if 'freshness' in context:
        from planner.physics.data_transport.freshness import age_of_information
        usable = [m for m in measurements if m['executed'] and m['usable'] and m['signal'] is not None]
        arrivals = sorted((m['received_at_s'],max(t for _,t in m['intervals_s'])) for m in usable
                          if m['delivery_status']=='DELIVERED' and m['received_at_s'] is not None)
        known = age_of_information(((generated,received) for received,generated in arrivals),start_s=context['start_s'],
            end_s=context['end_s'],initial_generated_at_s=context['freshness']['initial_generated_at_s'],control_check=control_check)
        uncertain = not context['observation_history_complete'] or any(m['executed'] and (
            m['usable'] is None or m['usable'] and (m['signal'] is None or m['delivery_status']=='UNKNOWN' or m['delivery_status']=='DELIVERED' and m['received_at_s'] is None)) for m in measurements)
        age['receiver_age'] = {'receiver_id':context['freshness']['receiver_id'],'generation_clock':'last_exposure_end',
            'status':'UNKNOWN' if uncertain else known['status'],'known_receipts':known}
        for key in ('final_age_s','mean_age_s','maximum_age_s'):
            metrics['receiver_'+key] = None if uncertain else known[key]
        coverage = union(span for m in usable for span in m['intervals_s'])
        left = context['start_s']
        gaps = []
        for begin,end in coverage:
            gaps.append(begin-left)
            left = end
        gaps.append(context['end_s']-left)
        history_known = context['observation_history_complete'] and not any(
            m['executed'] and (m['usable'] is None or m['usable'] and m['signal'] is None) for m in measurements)
        metrics['usable_monitoring_fraction'] = duration(coverage)/(context['end_s']-context['start_s']) if history_known else None
        metrics['maximum_monitoring_gap_s'] = max(gaps) if history_known else None
    return {'metrics': metrics, **age, 'detections': detections, 'receiver_detections': receiver_detections, 'event_delivery_times': event_times,
        'receiver_matches': [{'detection_id': receiver_detections[i]['detection_id'], 'event_id': events[j]['event_id']} for i, j in receiver_pairs], 'matches': [
        {'detection_id': detections[i]['detection_id'], 'event_id': events[j]['event_id']} for i, j in pairs],
        'response_unavailable': unavailable, 'censored_event_ids': censored, 'unknown_measurement_ids': unknown,
        'status': 'VALID' if complete and not delivery_unknown and not timing_unknown else 'UNKNOWN',
        'delivery_timing_status': 'UNKNOWN' if timing_unknown else 'evaluated_for_available_detections',
        'timing_definition': 'first receiver-processed positive prefix meeting overlap rule, conditional on matched unambiguous events',
        'receiver_policy': 'run detector on received and processed measurements only; unavailable samples cannot bridge components',
        'matching': 'maximum_cardinality_one_to_one_positive_interval_overlap; gaps_are_not_observations'}


class SolarEventScienceEngine:
    """Временное покрытие и обнаружимость событий по измерениям и явному отклику."""

    SCENARIOS = ('spacecraft',)
    IMPLEMENTATION_FILES = {'schema': 'schemas/solar-event-observations-1.0.json',
        'intervals': 'spacecraft_masks.py', 'age':'../../../physics/data_transport/freshness.py', 'parameters': '../../parameters.py', 'labels': '../label_sources.py'}
    IMPLEMENTATION_PACKAGES = ('scipy', 'numpy', 'jsonschema')

    def __init__(self, *, scenarios=None):
        self.control_check = None
        self.spec = engine_spec(type(self), 'science', 'solar_events', scenarios=scenarios,
                                instrument_response_required=True, delivered_detection=True, event_catalog=True)

    def bind_run_control(self, control):
        self.control_check = control.check

    def infer(self, dataset):
        if dataset.provenance.get('data_hash') != digest({'context': dataset.arrays, 'measurements': dataset.records}):
            raise PlannerError('SOLAR_DATA_CHANGED', 'Сохранённые данные/отклик изменились')
        if dataset.provenance.get('source_kind') not in set(get_args(SourceKind)) - {'unknown'}:
            raise PlannerError('SOLAR_SOURCE_UNKNOWN', 'Нужно явное происхождение измерений/модельное допущение')
        if not isinstance(dataset.provenance.get('source_ref'), str) or not dataset.provenance['source_ref'].strip():
            raise PlannerError('SOLAR_SOURCE_UNKNOWN', 'Нужно происхождение измерений')
        report = solar_summary(dataset.arrays, dataset.records, control_check=self.control_check)
        value = ScienceEvaluation(name='science-' + dataset.name, metrics=report['metrics'], metric_units={**UNITS,
                **{key:'s' for key in report['metrics'] if key.startswith('receiver_') and key.endswith('_age_s')},
                **({'usable_monitoring_fraction':'1','maximum_monitoring_gap_s':'s'} if 'receiver_age' in report else {})},
            inference={key: value for key, value in report.items() if key != 'metrics'}, fidelity=dataset.fidelity,
            applicability=['Scalar threshold detector; не модель классификации изображений вспышки',
                'Отклик/экспозиция/threshold заданы явно; геометрическое покрытие не является обнаружением',
                'Truth используется только после детектора; цензурированные события и неполные данные дают unknown',
                'Timing относится к доступным данным, не заменяет общий AoI получателя'],
            provenance={'engine': self.spec.clone(), 'data_hash': dataset.provenance['data_hash'],
                'source_ref': dataset.provenance.get('source_ref'), 'source_kind': dataset.provenance.get('source_kind'),
                'hardware_certified': False})
        return declare(value, dataset, producer='solar.scalar_threshold_events', kind='validated_science_outcome', quality=('detections', 'matches'))
