"""One receiver catalogue from verified channels of one saved asset-study run.

Product IDs are retained globally; retransmitted copies do not become new data.
Streams are separate by default. Equivalence is explicit and source-referenced.
"""

import json
from copy import deepcopy
from datetime import datetime
from typing import ClassVar

from mission_planner.domain import EngineProfile, ScenarioSnapshot, SyntheticDataset
from mission_planner.domain.plans import schedule_hash
from mission_planner.errors import PlannerError
from mission_planner.plugins.experiment.asset_studies import RESULT, read_asset_result, read_study
from mission_planner.plugins.science.data_transport.delivery_metrics import (
    delivery_dataset,
    read_delivery_dataset,
)
from mission_planner.plugins.science_channels import read_channel_result
from mission_planner.ports.operation import object_schema
from mission_planner.ports.runtime_budget import memory_budget_bytes
from mission_planner.ports.tasks import ScenarioTask
from mission_planner.storage.local_project_store import digest


def combine_deliveries(sources, *, receiver_id, world_ref, stream_mapping=None, equivalence_source_ref=None,
                       memory_limit_bytes=None, control_check=None):
    """Merge supplied receiver views; caller is responsible for world membership.

The task below verifies membership against execution/channel hashes. This pure
function is also usable for explicit imported evidence, never by summing traffic.
"""
    if (not isinstance(receiver_id, str) or not receiver_id.strip() or not isinstance(world_ref, str) or not world_ref.strip()
            or stream_mapping is not None and not isinstance(stream_mapping, dict)
            or equivalence_source_ref is not None and (not isinstance(equivalence_source_ref, str) or not equivalence_source_ref.strip())):
        raise PlannerError('RECEIVER_COLLECTION_INVALID', 'Нужны получатель, ссылка на мир и явная карта потоков при объединении')
    limit = memory_limit_bytes if memory_limit_bytes is not None else 256 * 1024**2
    if type(limit) is not int or limit < 1:
        raise PlannerError('RECEIVER_COLLECTION_INVALID', 'Предел памяти задаётся положительным целым')
    if (budget := memory_budget_bytes()) is not None:
        limit = min(limit, budget)
    seen, kinds, products, streams, receipts, evidence, bindings = set(), set(), {}, {}, [], [], []
    product_sources = {}
    clock = first_scene = None
    quantum = None
    complete, reserved = True, 0
    for source_id, dataset in sources:
        if control_check is not None:
            control_check()
        if not isinstance(source_id, str) or not source_id.strip() or source_id in seen:
            raise PlannerError('RECEIVER_COLLECTION_INVALID', 'Нужны уникальные ID источников')
        seen.add(source_id)
        context, incoming = read_delivery_dataset(dataset)
        if context['receiver_id'] != receiver_id:
            raise PlannerError('RECEIVER_MISMATCH', 'Нельзя смешивать данные разных получателей', source_id=source_id)
        actual_clock = (datetime.fromisoformat(dataset.scenario.epoch_utc), dataset.scenario.horizon_s,
                        context['start_s'], context['end_s'])
        if clock is not None and actual_clock != clock:
            raise PlannerError('RECEIVER_CLOCK_MISMATCH', 'Нужны одна эпоха, горизонт и окно анализа')
        clock = actual_clock
        if first_scene is None:
            first_scene = dataset.scenario
        quantum = dataset.scenario.time_quantum_s if quantum is None else min(quantum, dataset.scenario.time_quantum_s)
        local_streams = {row['stream_id'] for row in context['streams']}
        mapping = ({name: json.dumps([source_id, name], ensure_ascii=False, separators=(',', ':')) for name in local_streams}
                   if stream_mapping is None else stream_mapping.get(source_id))
        if (not isinstance(mapping, dict) or set(mapping) != local_streams
                or any(not isinstance(name, str) or not name.strip() for name in mapping.values())):
            raise PlannerError('RECEIVER_STREAM_MAPPING_INVALID', 'Карта должна покрывать каждый входной поток ровно один раз')
        reserve = (2048 * len(context['products']) + 1024 * len(incoming) + 1024 * len(local_streams)
                   + len(json.dumps({'context': context, 'receipts': incoming}, ensure_ascii=False).encode()) * 6)
        reserved += reserve
        if reserved > limit:
            raise PlannerError('SCIENCE_MEMORY_BUDGET', 'Каталог получателя превышает бюджет дополнительных данных', estimated_bytes=reserved, limit_bytes=limit)
        kinds.add(dataset.provenance['source_kind'])
        complete = complete and context['receipt_history_complete']
        evidence.append({'source_id': source_id, 'dataset_name': dataset.name, 'data_hash': dataset.provenance['data_hash'],
                         'source_kind': dataset.provenance['source_kind'], 'source_ref': dataset.provenance['source_ref']})
        for row in context['streams']:
            name = mapping[row['stream_id']]
            streams.setdefault(name, []).append(row['initial_generated_at_s'])
            bindings.append({'source_id': source_id, 'input_stream_id': row['stream_id'], 'output_stream_id': name,
                             'initial_source_ref': row['source_ref']})
        for product in context['products']:
            if control_check is not None:
                control_check()
            key = product['product_id']
            value = {field: deepcopy(item) for field, item in product.items() if field != 'source_ref'}
            value['stream_id'] = mapping[product['stream_id']]
            if key in products and products[key] != value:
                raise PlannerError('RECEIVER_PRODUCT_CONFLICT', 'Один product_id имеет несовместимые содержание или поток', product_id=key)
            products[key] = value
            product_sources.setdefault(key, []).append({'source_id': source_id, 'source_ref': product['source_ref']})
        receipts.extend({**deepcopy(row), 'source_ref': 'input:' + source_id + ':' + row['source_ref']} for row in incoming)
    if not seen or stream_mapping is not None and set(stream_mapping) != seen:
        raise PlannerError('RECEIVER_COLLECTION_INVALID', 'Нужны данные и точный состав источников в карте потоков')
    output_streams = []
    for name, initial_values in sorted(streams.items()):
        if len(initial_values) > 1 and not equivalence_source_ref:
            raise PlannerError('RECEIVER_STREAM_EQUIVALENCE_REQUIRED', 'Объединение потоков требует явного обоснования эквивалентности')
        known = [value for value in initial_values if value is not None]
        latest = max(known) if known else None
        if any(value is None for value in initial_values) and latest != clock[2]:
            latest = None
        output_streams.append({'stream_id': name, 'initial_generated_at_s': latest,
                               'source_ref': 'collection-initial:' + digest([world_ref, name, sorted(initial_values, key=lambda value: (value is None, value or 0.))])})
    evidence.sort(key=lambda row: row['source_id'])
    bindings.sort(key=lambda row: (row['source_id'], row['input_stream_id']))
    for key, value in products.items():
        product_sources[key].sort(key=lambda row: (row['source_id'], row['source_ref']))
        value['source_ref'] = 'collection-product:' + digest(product_sources[key])
    context = {'schema_version': 'delivery-observations-1.0', 'receiver_id': receiver_id,
        'start_s': clock[2], 'end_s': clock[3], 'units': {'time': 's', 'volume': 'byte'},
        'receipt_history_complete': complete, 'streams': output_streams,
        'products': [products[key] for key in sorted(products)]}
    receipts.sort(key=lambda row: (row['received_at_s'], row['product_id'], row['source_ref'], str(row['usable'])))
    source_kind = next(iter(kinds)) if len(kinds) == 1 else 'synthetic' if 'synthetic' in kinds else 'user_assumption'
    scene = ScenarioSnapshot(name='receiver-analysis', scenario='data_delivery', epoch_utc=clock[0].isoformat(),
        horizon_s=first_scene.horizon_s, time_quantum_s=quantum,
        profile=EngineProfile(name='receiver-analysis', scheduler='', outer='', twin='', observation='', science='data_freshness'),
        sandbox=True, config={'receiver_id': receiver_id, 'world_ref': world_ref})
    dataset = delivery_dataset(scene, context=context, receipts=receipts,
        schedule_hash=digest({'world_ref': world_ref, 'sources': evidence}), source_ref=world_ref, source_kind=source_kind)
    dataset.provenance.update(source_datasets=evidence, stream_bindings=bindings, product_sources=product_sources,
        stream_equivalence_source_ref=equivalence_source_ref, time_grid_usage='not_used; exact receipt timestamps',
        identity_scope='globally meaningful product IDs within the declared world; not payload similarity',
        duplicate_scope='supplied usable receipt entries; not an inferred count of physical radio retransmissions')
    return dataset


class CollectReceiverData(ScenarioTask):
    """Общий каталог получателя из сохранённых L4 каналов одного исследования."""

    TASK = 'collect_receiver_data'
    PARAMETERS_SCHEMA = object_schema({'receiver_id': {'type': 'string'},
        'sources': {'type': 'object', 'minProperties': 1}, 'stream_mapping': {'type': ['object', 'null']},
        'equivalence_source_ref': {'type': ['string', 'null']}}, required=('receiver_id', 'sources'),
        error_code='RECEIVER_SELECTION_INVALID')
    RESULT_TYPES = (SyntheticDataset,)
    INPUT_FORMATS: ClassVar = {'dataproduct': (RESULT,)}

    def run_dataproduct(self, obj, attributes):
        if (not {'receiver_id', 'sources'} <= set(attributes)
                or set(attributes) - {'receiver_id', 'sources', 'stream_mapping', 'equivalence_source_ref'}
                or not isinstance(attributes['sources'], dict) or not attributes['sources']):
            raise PlannerError('RECEIVER_SELECTION_INVALID', 'Нужны receiver_id и источники по asset_id')
        report = read_asset_result(self.planner.materialize(obj))
        study_product = self.planner.materialize(self.planner.project.get_item(report['study_name']))
        read_study(study_product)
        if study_product.provenance['study_hash'] != report['study_hash']:
            raise PlannerError('RECEIVER_SOURCE_CHANGED', 'Результат относится к другому определению исследования')
        assets = {row['asset_id']: row for row in report['assets']}
        selected = attributes['sources']
        if set(selected) - set(assets):
            raise PlannerError('RECEIVER_SELECTION_INVALID', 'Выбран объект вне сохранённого исследования')
        def check():
            callback = self.planner.control if callable(self.planner.control) else getattr(self.planner.control, 'check', None)
            if callback is not None:
                callback()
        def sources():
            for asset_id in sorted(selected):
                check()
                choice, asset = selected[asset_id], assets[asset_id]
                if isinstance(choice, str):
                    choice = {'channel_id': choice}
                if (not isinstance(choice, dict) or not {'channel_id'} <= set(choice)
                        or set(choice) - {'channel_id', 'analysis_name'}
                        or any(not isinstance(value, str) or not value.strip() for value in choice.values())):
                    raise PlannerError('RECEIVER_SELECTION_INVALID', 'Укажите channel_id и необязательный analysis_name')
                analysis_name = choice.get('analysis_name', asset.get('analysis_result_name'))
                if not analysis_name or not asset['execution_name']:
                    raise PlannerError('RECEIVER_INPUT_UNAVAILABLE', 'Нет сохранённых исполнения и научных каналов объекта')
                analysis = read_channel_result(self.planner.materialize(self.planner.project.get_item(analysis_name)))
                execution = self.planner.materialize(self.planner.project.get_item(asset['execution_name']))
                context = execution.schedule.provenance.get('asset_study_context', {})
                if (context.get('study_hash') != report['study_hash'] or context.get('asset_id') != asset_id
                        or analysis['source_execution_name'] != execution.name or analysis['source_execution_hash'] != execution.fingerprint()
                        or analysis['source_schedule_hash'] != asset['schedule_hash'] or schedule_hash(execution.schedule) != asset['schedule_hash']):
                    raise PlannerError('RECEIVER_WORLD_MISMATCH', 'Нельзя объединять альтернативные исполнения или другой объект')
                matches = [row for row in analysis['channels'] if row['channel_id'] == choice['channel_id']]
                if len(matches) != 1:
                    raise PlannerError('RECEIVER_INPUT_UNAVAILABLE', 'Выбранный канал отсутствует')
                stored = self.planner.project.get_item(matches[0]['dataset_name'])
                if stored.fingerprint() != matches[0]['dataset_hash']:
                    raise PlannerError('RECEIVER_SOURCE_CHANGED', 'Сохранённый dataset изменился')
                dataset = self.planner.materialize(stored)
                if dataset.schedule_hash != asset['schedule_hash']:
                    raise PlannerError('RECEIVER_WORLD_MISMATCH', 'Dataset относится к другому расписанию')
                yield asset_id, dataset
        world = 'asset-study-result:' + obj.name + ':' + digest(report)
        result = combine_deliveries(sources(), receiver_id=attributes['receiver_id'], world_ref=world,
            stream_mapping=attributes.get('stream_mapping'), equivalence_source_ref=attributes.get('equivalence_source_ref'), control_check=check)
        omitted = sorted(set(assets) - set(selected))
        if omitted:
            result.arrays['receipt_history_complete'] = False
            result.provenance['data_hash'] = digest({'context': result.arrays, 'receipts': result.records})
        result.name = 'receiver-collection'
        result.provenance['receiver_collection'] = {'study_name': report['study_name'], 'study_hash': report['study_hash'],
            'study_result_name': obj.name, 'study_result_hash': digest(report), 'source_study_status': report['status'],
            'selected_asset_ids': sorted(selected), 'omitted_asset_ids': omitted,
            'scope': 'selected verified delivery channels of one study execution; no dynamics promotion or new transfers'}
        check()
        return self.keep(result)


TASKS = (CollectReceiverData,)
