"""L3 antennaarray, Training §18: механическая модель сети без ресурсов КА."""

from planner.plugins.twin.antenna.antenna_units import DRIVE_UNITS
from planner.plugins.twin.label_sources import empty_sources, origin, state_field

STATE_UNITS = {**DRIVE_UNITS, 'ready_s': 's'}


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
