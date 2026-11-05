"""L4 view of ground-available exposure from the actual L3 FIFO delivery record."""

import math

from mission_planner.errors import PlannerError
from mission_planner.plugins.science.spacecraft.spacecraft_masks import intersect
from mission_planner.plugins.science.spacecraft.spacecraft_masks import union


def _records(execution, action, band, receiver_id):
    """Select all required FIFO stripes and the declared logical receiver."""
    resource = execution.final_state.get("resources", {})
    clock = resource.get('data_delivery_clock', {})
    if (resource.get('storage_order') != 'fifo' or clock.get('status') != 'VALID'
            or receiver_id is not None and clock.get('receiver_id') != receiver_id
            or 'data_delivery_events' not in resource):
        return None
    selected = [stream for stream in action.parameters.get("recording_streams", [])
                if stream.get("band", action.parameters.get("bands", [None])[0]
                              if len(action.parameters.get("bands", [])) == 1 else None) == band]
    if not selected:
        return None
    groups = {index for stream in selected for index, fraction in enumerate(stream["group_fractions"]) if fraction > 0}
    if not groups:
        return None
    records = {group: [row for row in resource['data_delivery_events'] if row['action_id'] == action.name
                      and row['band'] == band and row['group_index'] == group] for group in sorted(groups)}
    for rows in records.values():
        for row in rows:
            if row.get('received_start_s') is None or row.get('received_end_s') is None:
                return None
            keys = ('start_s', 'end_s', 'received_start_s', 'received_end_s')
            if (any(type(row.get(key)) not in (int, float) or not math.isfinite(row[key]) for key in keys)
                    or row['end_s'] <= row['start_s'] or row['received_end_s'] < row['received_start_s']
                    or row['received_start_s'] < row['start_s'] or row['received_end_s'] < row['end_s']):
                raise PlannerError('DELIVERY_RECEIPT_INVALID', 'Неверные часы FIFO receipt')
    return records


def delivered_intervals(execution, action, band, *, receiver_id=None, as_of_s=None):
    """None means missing arrival evidence, [] means known zero delivered exposure.

    A band striped across groups is usable only over the intersection delivered
    from every contributing group. Piecewise affine clock maps allow clipping at
    the requested reception time, even when the last byte arrives after horizon.
    Unidentified initial buffer contents never become science.
    """
    records = _records(execution, action, band, receiver_id)
    if records is None:
        return None
    instant = execution.schedule.scenario.horizon_s if as_of_s is None else as_of_s
    if type(instant) not in (int, float) or not math.isfinite(instant):
        raise PlannerError('DELIVERY_RECEIPT_INVALID', 'Нужно конечное время получателя')
    by_group = []
    for rows in records.values():
        intervals = []
        for row in rows:
            if instant < row['received_start_s']:
                continue
            end = row['end_s']
            if instant < row['received_end_s']:
                fraction = (instant - row['received_start_s']) / (row['received_end_s'] - row['received_start_s'])
                end = row['start_s'] + fraction * (row['end_s'] - row['start_s'])
            intervals.append([max(action.start_s, row['start_s']), min(action.get_end_s(), end)])
        by_group.append(union(intervals))
    return intersect(by_group)


def delivery_receipt(execution, action, band, *, receiver_id=None):
    """Whole-action/band product receipt; all stripes and all data are required."""
    records = _records(execution, action, band, receiver_id)
    if records is None:
        return {'status': 'UNKNOWN', 'received_at_s': None, 'reason': 'arrival_clock_or_recording_lineage_unavailable'}
    latest = None
    for rows in records.values():
        coverage = union((max(row['start_s'], action.start_s), min(row['end_s'], action.get_end_s())) for row in rows)
        if coverage != [[action.start_s, action.get_end_s()]]:
            return {'status': 'NOT_DELIVERED', 'received_at_s': None, 'reason': 'not_fully_transmitted_in_forecast'}
        for row in rows:
            end = min(row['end_s'], action.get_end_s())
            if end <= max(row['start_s'], action.start_s):
                continue
            fraction = (end - row['start_s']) / (row['end_s'] - row['start_s'])
            received = row['received_start_s'] + fraction * (row['received_end_s'] - row['received_start_s'])
            latest = received if latest is None else max(latest, received)
    return {'status': 'DELIVERED', 'received_at_s': latest, 'reason': None,
            'scope': 'complete_product_at_common_receiver_under_declared_constant_delay_model'}
