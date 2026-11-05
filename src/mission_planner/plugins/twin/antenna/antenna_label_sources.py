"""L3 antennaarray, Training §18: механическая модель сети без ресурсов КА."""

from mission_planner.plugins.twin.label_sources import empty_sources, origin, state_field


STATE_UNITS = {'az_deg': 'deg', 'el_deg': 'deg', 'az_velocity_deg_s': 'deg/s',
               'el_velocity_deg_s': 'deg/s', 'cumulative_slew_deg': 'deg', 'long_slew_count': '1', 'ready_s': 's'}


def sources(execution):
    """Станции и единицы объявляет антенный twin, не общий dataset builder."""
    result = empty_sources()
    for station, state in execution.final_state.items():
        if not isinstance(state, dict):
            continue
        for name, unit in STATE_UNITS.items():
            state_field(result['state'], execution.final_state, [station, name],
                origin('antenna.drive', name, unit, 'configured_kinematics'))
    result['telemetry'] = {name: origin('antenna.drive', name, unit, 'configured_kinematics')
                           for name, unit in execution.telemetry_units.items()}
    result['execution'] = {name: origin('antenna.minimum_slew', name, unit, 'kinematic_trace_reduction')
                           for name, unit in execution.metric_units.items()}
    return result
