"""Цифровые потоки наблюдений в модели загрузки общей шины."""


def apply_recording_bus(goal, resource, *, parameter_registry=None):
    """Запись занимает шину своим явным цифровым потоком, в bit/s."""
    from planner.plugins.twin.spacecraft.spacecraft_resources import recording_rates
    streams = goal.parameters.get('recording_streams', [])
    if not streams:
        return
    groups = len(streams[0]['group_fractions'])
    rate = float(sum(recording_rates(streams, groups, parameter_registry=parameter_registry))) * 8
    if resource not in goal.resources:
        goal.resources = [*goal.resources, resource]
    goal.parameters['recording_bus_resource'] = resource
    goal.parameters['resource_demands'] = {**goal.parameters.get('resource_demands', {}), resource: rate}
