"""Build products for complete, usable actions and bands from spacecraft L3 and record receiver times.

Granularity and generation timestamp are explicit. Partial raw frames remain in
the resource ledger; they are not fabricated as complete scientific products.
Logical identities depend on acquisition, not the downlink/recovery schedule.
"""

from planner.runtime.engines.implementation import engine_spec
from planner.domain.plans import schedule_hash
from planner.errors import PlannerError
from planner.plugins.science.data_transport.delivery_metrics import delivery_dataset
from planner.plugins.science.data_transport.delivery_metrics import validate_delivery_data
from planner.plugins.science.spacecraft.spacecraft import SingleDishObservationEngine
from planner.plugins.science.spacecraft.coverage.delivery import packet_delivery, receiver_history_complete, recording_streams
from planner.plugins.science.spacecraft.coverage.masks import assessment
from planner.plugins.science.spacecraft.coverage.masks import intersect
from planner.plugins.science.spacecraft.coverage.masks import complete_intervals
from planner.ports.execution.measurements import measured_engine_method
from planner.storage.local_project_store import digest


def packet_configuration(snapshot):
    return _packet_inputs(snapshot)[0]


def _packet_inputs(snapshot):
    config = snapshot.config.get('science', {}).get('delivery')
    if (not isinstance(config, dict) or set(config) != {'asset_id', 'receiver_id', 'streams', 'generation_timestamp', 'product_granularity'}
            or any(not isinstance(config.get(key), str) or not config[key].strip() for key in ('asset_id', 'receiver_id'))
            or config['generation_timestamp'] != 'acquisition_end' or config['product_granularity'] != 'action_band'
            or not isinstance(config['streams'], list) or not config['streams']):
        raise PlannerError('DELIVERY_PROFILE_INVALID', 'Нужны asset/receiver, streams, acquisition_end и action_band granularity')
    context = {'schema_version': 'delivery-observations-1.0', 'receiver_id': config['receiver_id'],
        'start_s': 0., 'end_s': snapshot.horizon_s, 'streams': config['streams'], 'products': [],
        'units': {'time': 's', 'volume': 'byte'}, 'receipt_history_complete': False}
    validate_delivery_data(context, [])
    return config, context


class PacketDeliveryObservationEngine(SingleDishObservationEngine):
    """Продукты создаются из исполненных наблюдений; поступление — из часов FIFO."""

    IMPLEMENTATION_FILES = {
        'delivery_schema': '../data_transport/schemas/delivery-observations-1.0.json', 'delivery_metrics': '../data_transport/delivery_metrics.py',
        'delivery_time': 'coverage/delivery.py', 'resource_rates': '../../twin/spacecraft/spacecraft_resources.py',
        'fifo': '../../twin/spacecraft/spacecraft_storage.py', 'fluid_clock': '../../../physics/data_transport/fluid_fifo.py',
        'clock_parameters': '../../twin/spacecraft/radio/delivery_clock.py', 'parameters': '../../parameters.py',
        'fragment_coverage': '../../../physics/data_transport/coverage.py'}

    def __init__(self):
        self.spec = engine_spec(type(self), 'observation', 'packet_delivery', complete_products=True,
            receiver_clock_required=True, observation_assessment=True, hardware_data_masks=True,
            fault_models=['scan_failed', 'calibrator_unavailable', 'target_unavailable', 'ground_station_unavailable'])

    @measured_engine_method('l4_synthetic_runs')
    def generate(self, execution, seed=42):
        from planner.plugins.twin.spacecraft.spacecraft_resources import recording_rates
        scene = execution.schedule.snapshot
        config, context = _packet_inputs(scene)
        plan_hash = schedule_hash(execution.schedule)
        receipts, unavailable, delivered = [], [], {}
        known_streams = {row['stream_id'] for row in config['streams']}
        resource = execution.final_state.get('resources', {})
        history_complete = execution.success and receiver_history_complete(resource, config['receiver_id'])
        reference = 'execution:' + execution.name + ':' + plan_hash
        for action, _, by_band, completion, *_ in self._exposures(execution):
            stream_map = action.parameters.get('information_streams', {})
            intervals_by_band = []
            for band_record in by_band:
                band = band_record['band']
                stream_id = stream_map.get(band)
                streams = recording_streams(action, band)
                if stream_id not in known_streams or not streams:
                    unavailable.append({'action_id': action.name, 'band': band, 'reason': 'stream_identity_or_recording_model_missing'})
                    history_complete = False; intervals_by_band.append([]); continue
                try:
                    rates = recording_rates(streams, len(scene.config['resources']['storage']['capacity_bytes']),
                                            parameter_registry=scene.config.get('parameter_registry'))
                except PlannerError as error:
                    if error.code not in ('0986_RECORDING_RATE_UNKNOWN', '0856_PARAMETER_NOT_FOUND', '0868_PARAMETER_VALUE_UNKNOWN', '0865_PARAMETER_SOURCE_UNKNOWN'):
                        raise
                    unavailable.append({'action_id': action.name, 'band': band, 'reason': error.code})
                    history_complete = False; intervals_by_band.append([]); continue
                identity = {'asset_id': config['asset_id'], 'epoch_utc': scene.epoch_utc, 'goal_id': action.goal_id,
                            'band': band, 'start_s': action.start_s, 'end_s': action.get_end_s()}
                product_id = 'acquisition-' + digest(identity)
                context['products'].append({'product_id': product_id, 'stream_id': stream_id, 'generated_at_s': action.get_end_s(),
                    'size_bytes': float(sum(rates)) * action.duration_s,
                    'deadline_s': action.parameters.get('delivery_deadline_s'), 'source_ref': reference + ':' + action.name})
                usable = complete_intervals(action, band_record['intervals_s']) and completion > 0
                receipt, intervals = packet_delivery(execution, action, band, config['receiver_id'], streams, usable)
                if receipt['status'] == 'DELIVERED':
                    receipts.append({'product_id': product_id, 'received_at_s': receipt['received_at_s'],
                                     'usable': usable, 'source_ref': reference + ':FIFO-clock'})
                elif receipt['status'] == 'UNKNOWN':
                    history_complete = False
                    unavailable.append({'action_id': action.name, 'band': band, 'reason': receipt['reason']})
                intervals_by_band.append(intervals or [])
            delivered[action.name] = intersect(intervals_by_band)
        context['receipt_history_complete'] = history_complete
        dataset = delivery_dataset(scene, context=context, receipts=receipts, schedule_hash=plan_hash,
            source_ref=reference, source_kind='synthetic')
        dataset.name = 'packet-data-' + execution.name
        assessed = assessment(execution.schedule, self.exposure_actions(execution.schedule), delivered)
        if not history_complete:
            assessed['success'] = None
        dataset.provenance.update(engine=self.spec.clone(), seed=seed, observation_assessment=assessed,
            unavailable_products=unavailable, asset_id=config['asset_id'], product_granularity='action_band',
            generation_timestamp='acquisition_end', identity_scope='one modeled world; alternative runs must not be merged as simultaneous observations')
        return dataset
