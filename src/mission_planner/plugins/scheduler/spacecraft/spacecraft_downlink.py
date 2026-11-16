"""Сценарии spacecraft/svlbi: два БРТК по 600 Mbit/s как отдельные L2 цели.

Геометрия крепления, станция, мощность и общая шина — явные входы проекта.
Корпусом управляют другие действия; downlink использует их фактический trace.
"""

from copy import deepcopy

from mission_planner.domain import Goals, ObservationGoal, TimeWindow
from mission_planner.errors import PlannerError


def apply_recording_bus(goal, resource, *, parameter_registry=None):
    """Запись занимает шину своим явным цифровым потоком, в bit/s."""
    from mission_planner.plugins.twin.spacecraft.spacecraft_resources import recording_rates
    streams = goal.parameters.get('recording_streams', [])
    if not streams:
        return
    groups = len(streams[0]['group_fractions'])
    rate = float(sum(recording_rates(streams, groups, parameter_registry=parameter_registry))) * 8
    if resource not in goal.resources:
        goal.resources = [*goal.resources, resource]
    goal.parameters['recording_bus_resource'] = resource
    goal.parameters['resource_demands'] = {**goal.parameters.get('resource_demands', {}), resource: rate}


def paired_downlinks(name, *, start_s, end_s, ground_links, group_fractions,
                     additional_power_w, bus_resource, data_mode='independent'):
    """Два независимых канала либо две синхронные копии одного потока."""
    if len(ground_links) != 2 or len(additional_power_w) != 2 or data_mode not in {'independent', 'duplicate'}:
        raise PlannerError('DOWNLINK_INVALID', 'Нужны геометрия и мощность каждого из двух БРТК и data_mode')
    goals = Goals(name=name)
    for index, suffix in enumerate(('a', 'b')):
        parameters = {'soap': {'kind': 'none'}, 'produces_observations': False,
            'compatibility_class': 'downlink', 'channel_rates_bps': [600e6], 'data_mode': data_mode,
            'channel_ids': [suffix],
            'group_fractions': deepcopy(group_fractions), 'ground_links': [deepcopy(ground_links[index])],
            'additional_power_w': additional_power_w[index], 'resource_demands': {bus_resource: 600e6}}
        if data_mode == 'duplicate':
            parameters['data_stream_id'] = name
        goals.add(ObservationGoal(name=f'{name}-{suffix}', kind=f'downlink_{suffix}', target_id='', duration_s=end_s-start_s,
            resources=[f'brtk_{suffix}', bus_resource], parameters=parameters,
            windows=[TimeWindow(name=name, start_s=start_s, end_s=end_s)]))
    return goals
