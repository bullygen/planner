"""Receiver union, globally unique products, stream semantics and one-world lineage."""

from planner.domain import EngineProfile, ScenarioSnapshot
from planner.plugins.experiment.data_transport.receiver_collection import combine_deliveries
from planner.plugins.science.data_transport.delivery_metrics import delivery_dataset

def delivery(source, *, product='p', generated=2.0, received=4.0, size=20.0, initial=0.0, receiver='earth'):
    scene = ScenarioSnapshot(name=source, scenario='spacecraft', epoch_utc='2026-01-01T00:00:00Z', horizon_s=10.0, time_quantum_s=1.0, profile=EngineProfile(name='delivery', science='data_freshness'))
    context = {'schema_version': 'delivery-observations-1.0', 'receiver_id': receiver, 'start_s': 0.0, 'end_s': 10.0, 'units': {'time': 's', 'volume': 'byte'}, 'receipt_history_complete': True, 'streams': [{'stream_id': 'images', 'initial_generated_at_s': initial, 'source_ref': 'initial:' + source}], 'products': [{'product_id': product, 'stream_id': 'images', 'generated_at_s': generated, 'size_bytes': size, 'deadline_s': 9.0, 'source_ref': 'acquisition:' + product}]}
    data = delivery_dataset(scene, context=context, receipts=[{'product_id': product, 'received_at_s': received, 'usable': True, 'source_ref': 'link:' + source}], schedule_hash='literal-schedule', source_ref=source, source_kind='synthetic')
    data.name = source
    return data

def merge(a, b, **options):
    return combine_deliveries([('a', a), ('b', b)], receiver_id='earth', world_ref='literal-world', **options)

__test__ = False
