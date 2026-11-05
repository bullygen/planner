"""L4 delivery/age metrics shared by solar monitoring and spacecraft fleets.

One dataset represents one explicit receiver. Streams keep independent clocks;
one fresh instrument never refreshes another. Receipts are data, not channel
capacity estimates. This evaluator neither generates nor invents transmissions.
"""

import json
import math
from collections import defaultdict
from copy import deepcopy
from functools import lru_cache
from pathlib import Path
from typing import get_args

from jsonschema import Draft202012Validator
from referencing import Registry

from mission_planner.app.registry import engine_spec
from mission_planner.domain import ScienceEvaluation, SyntheticDataset
from mission_planner.errors import PlannerError
from mission_planner.physics.data_transport.freshness import age_of_information
from mission_planner.plugins.parameters import SourceKind
from mission_planner.plugins.science.label_sources import declare
from mission_planner.storage.local_project_store import digest

FORMAT = 'delivery-observations-1.0'
METRIC_UNITS = {
    'unique_delivered_bytes': 'byte', 'available_unique_bytes_by_end': 'byte',
    'known_usable_delivered_bytes': 'byte', 'known_usable_products': '1', 'duplicate_usable_receipts': '1',
    'unconfigured_deadlines': '1', 'pending_deadlines': '1', 'due_deadlines': '1',
    'deadline_success_fraction': '1', 'mean_delivery_latency_s': 's', 'maximum_delivery_latency_s': 's',
    'worst_stream_mean_age_s': 's', 'worst_stream_maximum_age_s': 's', 'worst_stream_final_age_s': 's',
}


@lru_cache(maxsize=1)
def _schema():
    return json.loads(Path(__file__).with_name('schemas').joinpath(FORMAT + '.json').read_text())


def validate_delivery_data(context, receipts):
    value = {'context': context, 'receipts': receipts}
    try:
        json.dumps(value, allow_nan=False)
        error = next(Draft202012Validator(_schema(), registry=Registry()).iter_errors(value), None)
    except (TypeError, ValueError, OverflowError) as error:
        raise PlannerError('DELIVERY_DATA_INVALID', 'Нужны конечные JSON данные доставки') from error
    if error is not None:
        raise PlannerError('DELIVERY_DATA_INVALID', 'Данные не соответствуют схеме', path=list(error.absolute_path), reason=error.message)
    start, end = context['start_s'], context['end_s']
    if end <= start or not math.isfinite(end - start):
        raise PlannerError('DELIVERY_DATA_INVALID', 'Нужен конечный интервал положительной длины')
    streams = [row['stream_id'] for row in context['streams']]
    if len(streams) != len(set(streams)) or any(row['initial_generated_at_s'] is not None and row['initial_generated_at_s'] > start
                                              for row in context['streams']):
        raise PlannerError('DELIVERY_DATA_INVALID', 'Уникальные streams требуют причинного начального состояния')
    products = {row['product_id']: row for row in context['products']}
    if len(products) != len(context['products']):
        raise PlannerError('DELIVERY_PRODUCT_CONFLICT', 'Повтор product_id: каталог хранит логический продукт ровно один раз')
    for product in products.values():
        if (product['stream_id'] not in streams or product['generated_at_s'] > end
                or product['deadline_s'] is not None and product['deadline_s'] < product['generated_at_s']):
            raise PlannerError('DELIVERY_DATA_INVALID', 'Неверные stream, время генерации или deadline')
    for receipt in receipts:
        product = products.get(receipt['product_id'])
        if product is None or receipt['received_at_s'] < product['generated_at_s']:
            raise PlannerError('DELIVERY_DATA_INVALID', 'Поступление неизвестного продукта или поступление до генерации')
    return products


def delivery_dataset(scenario, *, context, receipts, schedule_hash, source_ref, source_kind):
    """Package supplied observations without inventing missing receipts or initial age."""
    validate_delivery_data(context, receipts)
    if not isinstance(source_ref, str) or not source_ref.strip() or source_kind not in get_args(SourceKind):
        raise PlannerError('DELIVERY_SOURCE_INVALID', 'Нужны источник и явный вид происхождения')
    return SyntheticDataset(name='delivery-observations', scenario=scenario.clone(), schedule_hash=schedule_hash,
        records=deepcopy(receipts), arrays=deepcopy(context), fidelity='timestamped_delivery_model',
        provenance={'data_hash': digest({'context': context, 'receipts': receipts}),
                    'source_ref': source_ref, 'source_kind': source_kind, 'hardware_certified': False})


def _delivery_identity(dataset):
    if not isinstance(dataset, SyntheticDataset) or dataset.arrays.get('schema_version') != FORMAT:
        raise PlannerError('DELIVERY_DATA_FORMAT_INVALID', 'Нужен dataset полного формата delivery-observations-1.0')
    try:
        actual_hash = digest({'context': dataset.arrays, 'receipts': dataset.records})
    except (TypeError, ValueError, OverflowError) as error:
        raise PlannerError('DELIVERY_DATA_INVALID', 'Dataset доставки должен содержать конечные JSON данные') from error
    if dataset.provenance.get('data_hash') != actual_hash:
        raise PlannerError('DELIVERY_DATA_CHANGED', 'Источники доставки изменились после фиксации')
    if (dataset.provenance.get('source_kind') not in get_args(SourceKind)
            or not isinstance(dataset.provenance.get('source_ref'), str) or not dataset.provenance['source_ref'].strip()):
        raise PlannerError('DELIVERY_SOURCE_INVALID', 'Происхождение receipt не задано')
    if dataset.provenance['source_kind'] == 'unknown':
        raise PlannerError('DELIVERY_SOURCE_UNKNOWN', 'Неизвестный источник не подтверждает измеренную доставку')


def read_delivery_dataset(dataset):
    """Validate frozen receiver evidence without performing the scientific analysis."""
    _delivery_identity(dataset)
    validate_delivery_data(dataset.arrays, dataset.records)
    return dataset.arrays, dataset.records


def delivery_summary(context, receipts, *, segment_sink=None, control_check=None):
    """Deduplicate logical products, distinguish censored deadlines and integrate age.

    Missing receipt history or relevant unknown quality makes full-window totals
    unknown. Values from known usable receipts remain separately labelled. This
    conservative policy does not declare an unreceived product irrecoverably lost.
    """
    products = validate_delivery_data(context, receipts)
    start, end = context['start_s'], context['end_s']
    first, unknown, attempts = {}, set(), defaultdict(int)
    for row in receipts:
        if control_check is not None:
            control_check()
        if row['received_at_s'] > end:
            continue
        if row['usable'] is None:
            unknown.add(row['product_id'])
        elif row['usable']:
            key = row['product_id']
            attempts[key] += 1
            if key not in first or row['received_at_s'] < first[key]['received_at_s']:
                first[key] = row
    complete = context['receipt_history_complete'] and not unknown
    window_products = [products[key] for key, row in first.items() if row['received_at_s'] >= start]
    known_volume = math.fsum(row['size_bytes'] for row in window_products)
    available_volume = math.fsum(products[key]['size_bytes'] for key in first)
    latencies = [first[row['product_id']]['received_at_s'] - row['generated_at_s'] for row in window_products]
    if not all(math.isfinite(value) for value in (known_volume, available_volume, *latencies)):
        raise PlannerError('DELIVERY_NUMERIC_RANGE', 'Объём или задержка вне конечного диапазона')
    due = [row for row in products.values() if row['deadline_s'] is not None and start <= row['deadline_s'] <= end]
    successes = sum(row['product_id'] in first and first[row['product_id']]['received_at_s'] <= row['deadline_s'] for row in due)
    streams = {}
    for stream in context['streams']:
        identifier = stream['stream_id']
        updates = sorted((row['received_at_s'], products[key]['generated_at_s']) for key, row in first.items()
                         if products[key]['stream_id'] == identifier)
        initial = stream['initial_generated_at_s']
        before = [generated for received, generated in updates if received < start]
        if before and initial is not None:
            initial = max([*before, initial])
        result = age_of_information(((generated, received) for received, generated in updates if received >= start),
            start_s=start, end_s=end, initial_generated_at_s=initial, control_check=control_check,
            segment_sink=(lambda row, key=identifier: segment_sink({'stream_id': key, **row})) if segment_sink else None)
        # Missing histories are never promoted by an apparently good known-only curve.
        relevant_unknown = any(products[key]['stream_id'] == identifier for key in unknown)
        if not context['receipt_history_complete'] or relevant_unknown:
            result = {'status': 'UNKNOWN', 'reason': 'receipt_history_or_usability_incomplete',
                      'mean_age_s': None, 'maximum_age_s': None, 'final_age_s': None,
                      'known_receipts_only': result}
        streams[identifier] = result
    def worst(key):
        values = [row[key] for row in streams.values()]
        return max(values) if all(value is not None for value in values) else None
    mean_latency = math.fsum(value / len(latencies) for value in latencies) if latencies else None
    metrics = {'unique_delivered_bytes': known_volume if complete else None,
        'available_unique_bytes_by_end': available_volume if complete else None,
        'known_usable_delivered_bytes': known_volume, 'known_usable_products': len(window_products),
        'duplicate_usable_receipts': sum(max(0, count - 1) for count in attempts.values()),
        'unconfigured_deadlines': sum(row['deadline_s'] is None for row in products.values()),
        'pending_deadlines': sum(row['deadline_s'] is not None and row['deadline_s'] > end for row in products.values()),
        'due_deadlines': len(due), 'deadline_success_fraction': successes / len(due) if complete and due else None,
        'mean_delivery_latency_s': mean_latency if complete else None,
        'maximum_delivery_latency_s': max(latencies) if complete and latencies else None,
        'worst_stream_mean_age_s': worst('mean_age_s'), 'worst_stream_maximum_age_s': worst('maximum_age_s'),
        'worst_stream_final_age_s': worst('final_age_s')}
    return {'status': 'VALID' if complete and all(row['status'] == 'VALID' for row in streams.values()) else 'UNKNOWN',
        'metrics': metrics, 'streams': streams, 'receipt_history_complete': context['receipt_history_complete'],
        'unknown_usability_products': sorted(unknown),
        'first_usable_receipts': {key: deepcopy(value) for key, value in first.items()},
        'loss_status': 'not_evaluated; absence_of_delivery_is_not_irrecoverable_loss',
        'known_only_scope': 'deduplicated supplied usable receipts; missing history may contain earlier copies',
        'deadline_cohort': 'declared_deadlines_in_closed_analysis_window; later_deadlines_are_pending'}


class DataFreshnessScienceEngine:
    """Уникальные пригодные продукты, задержка и AoI отдельного получателя."""

    SCENARIOS = ('spacecraft', 'svlbi', 'antennaarray', 'data_delivery')
    IMPLEMENTATION_FILES = {'age': '../../../physics/data_transport/freshness.py', 'schema': 'schemas/delivery-observations-1.0.json',
                            'label_sources': '../label_sources.py', 'parameters': '../../parameters.py'}

    def __init__(self, *, scenarios=None):
        self.control_check = None
        self.spec = engine_spec(type(self), 'science', 'data_freshness', scenarios=scenarios,
                                delivery_receipts=True, independent_streams=True, unknown_initial_state=True)

    def bind_run_control(self, control):
        self.control_check = control.check

    def infer(self, dataset):
        _delivery_identity(dataset)
        report = delivery_summary(dataset.arrays, dataset.records, control_check=self.control_check)
        value = ScienceEvaluation(name='science-' + dataset.name, metrics=report['metrics'], metric_units=dict(METRIC_UNITS),
            inference={key: value for key, value in report.items() if key != 'metrics'}, fidelity=dataset.fidelity,
            applicability=['Получатель и все streams заданы явно; разные streams не усредняются скрытыми весами',
                'AoI меняется при поступлении более свежей пригодной версии; исходное неизвестное состояние остаётся null',
                'Пропуск receipt не доказывает потерю данных; точность транспортной модели здесь не удостоверяется'],
            provenance={'engine': self.spec.clone(), 'data_hash': dataset.provenance['data_hash'],
                        'source_ref': dataset.provenance.get('source_ref'), 'source_kind': dataset.provenance.get('source_kind'),
                        'receiver_id': dataset.arrays['receiver_id'], 'hardware_certified': False,
                        'receiver_collection': deepcopy(dataset.provenance.get('receiver_collection'))})
        return declare(value, dataset, producer='delivery.timestamp_metrics', kind='validated_science_outcome', quality=('streams',))
