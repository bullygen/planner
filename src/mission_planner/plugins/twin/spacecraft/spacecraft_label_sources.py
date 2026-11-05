"""L3 spacecraft/svlbi, Training §18: явные производители физических labels.

SOAP отвечает за орбиту/ориентацию/маховики/тягу. Ресурсное ядро отдельно
считает электричество, запись/FIFO, потоки данных и заданный тепловой узел.
Здесь только паспорт уже полученных величин, без вычисления новой физики.
"""

import json

from mission_planner.plugins.twin.label_sources import empty_sources, origin, state_field


RESOURCE_FIELDS = {
    'battery_charge_ah': ('electrical', 'A h'), 'battery_reserve_margin_ah': ('electrical', 'A h'),
    'curtailed_energy_j': ('electrical', 'J'), 'load_current_a': ('electrical', 'A'),
    'load_w': ('power_load', 'W'), 'formatter_power_w': ('formatter', 'W'), 'solar_w': ('solar', 'W'),
    'temperature_k': ('thermal', 'K'),
    **{name: ('storage', 'byte') for name in ('storage_used_bytes', 'memory_free_bytes', 'sent_bytes',
        'generated_bytes', 'recorded_bytes', 'downlink_a_bytes', 'downlink_b_bytes', 'storage_lost_buffered_bytes',
        'storage_lost_unwritten_bytes', 'storage_lost_initial_bytes')},
}
NATIVE_FIELDS = {
    **{f'coord_{axis}': 'km' for axis in 'xyz'}, **{f'vel_{axis}': 'km/s' for axis in 'xyz'},
    **{f'quat_{axis}': '1' for axis in 'wxyz'}, **{f'omega_{axis}': 'rad/s' for axis in 'xyz'},
    **{f'torque_{axis}': 'N m' for axis in 'xyz'}, **{f'rw_{axis}': 'N m s' for axis in 'xyz'},
    **{f'ang_{axis}': 'N m s' for axis in 'xyz'}, **{f'center_of_pressure_{axis}': 'm' for axis in 'xyz'},
    **{f'delta_v_{axis}_m_s': 'm/s' for axis in 'xyz'},
    'delta_v_total_m_s': 'm/s', 'mass_kg': 'kg', 'propellant_used_kg': 'kg',
}


def resource_origins(state):
    """Тип топлива и калибровка тепла берутся из фактического результата L3."""
    result = {}
    for name, (component, unit) in RESOURCE_FIELDS.items():
        fidelity = {'thermal': state.get('thermal_status', 'not_modeled'),
                    'formatter': state.get('formatter_power_status', 'configured'),
                    'solar': state.get('solar_illumination_model', 'configured')}.get(component, 'configured_model')
        result[name] = origin('spacecraft.resources.' + component, name, unit, fidelity)
    if state.get('propellant_source') in ('soap_native', 'explicit_flow_profile'):
        result['propellant_kg'] = origin('spacecraft.resources.propellant', 'propellant_kg', 'kg',
            'initial_mass_minus_native_SOAP_consumption' if state['propellant_source'] == 'soap_native' else 'explicit_flow_profile')
    return result


def sources(execution):
    """Состояние, метрики и telemetry объявляются отдельно; IDs/индексы не экспортируются."""
    result = empty_sources()
    state = execution.final_state
    resource = state.get('resources', {})
    resources = resource_origins(resource)
    for name, descriptor in resources.items():
        state_field(result['state'], state, ['resources', name], descriptor)
    if resource.get('propellant_kg') is not None and 'propellant_kg' not in resources:
        # При abort в t=0 monitor публикует заданное начальное состояние.
        if state.get('time_s') == 0 and state.get('routine_termination') is not None:
            state_field(result['state'], state, ['resources', 'propellant_kg'],
                origin('scenario.initial_state', 'propellant_kg', 'kg', 'configured_initial_value'))
        else:
            from mission_planner.errors import PlannerError
            raise PlannerError('LABEL_SOURCE_INVALID', 'Для остатка топлива нужен явный propellant_source')
    for name, unit, quantity in (
        ('position_km', 'km', 'ephemeris.coord_xyz'), ('velocity_km_s', 'km/s', 'ephemeris.vel_xyz'),
        ('quaternion_wxyz', '1', 'ephemeris.quat_wxyz'),
        ('angular_velocity_body_rad_s', 'rad/s', 'telemetry.omega_xyz'),
        ('wheel_momenta_nms', 'N m s', 'telemetry.rw_i')):
        state_field(result['state'], state, [name], origin('SOAP', quantity, unit, 'native_sample'))
    for index, dump in enumerate(state.get('momentum_dumps', [])):
        for name, unit, producer, fidelity in (
            ('delta_v_icrf_m_s', 'm/s', 'SOAP', 'difference_of_native_samples'),
            ('delta_v_total_m_s', 'm/s', 'SOAP', 'difference_of_native_samples'),
            ('propellant_used_kg', 'kg', 'SOAP', 'difference_of_native_samples'),
            ('wheel_momenta_nms', 'N m s', 'SOAP', 'native_sample'),
            ('required_stabilization_s', 's', 'spacecraft.stabilization_policy', 'engineering_requirement'),
            ('scheduled_minimum_s', 's', 'spacecraft.stabilization_policy', 'grid_rounded_requirement')):
            state_field(result['state'], state, ['momentum_dumps', index, name], origin(producer, name, unit, fidelity))
    # Native telemetry и производные проверки имеют разные источники.
    result['telemetry'] = {name: origin('SOAP', ('ephemeris.' if name.startswith(('coord_', 'vel_', 'quat_')) else 'telemetry.') + name, unit, 'native_sample')
                           for name, unit in NATIVE_FIELDS.items()}
    result['telemetry'].update(resources)
    # Режимы formatter и происхождение solar/thermal могут меняться по трассе.
    # Источник min/max нельзя приписать только последнему отсчёту.
    fidelities = {}
    for row in execution.telemetry:
        if row.get('table') in ('telemetry', 'ephemeris'):
            continue
        for name, descriptor in resource_origins(row).items():
            if row.get(name) is not None:
                fidelities.setdefault(name, set()).add(descriptor['fidelity'])
                result['telemetry'].setdefault(name, descriptor)
    for name, values in fidelities.items():
        result['telemetry'][name] = {**result['telemetry'][name],
            'fidelity': next(iter(values)) if len(values) == 1 else 'mixed:' + json.dumps(sorted(values))}
    for index in range(len(execution.schedule.scenario.config['wheel_momentum_limits_nms'])):
        result['telemetry'][f'rw_{index+1}'] = origin('SOAP', f'telemetry.rw_{index+1}', 'N m s', 'native_sample')
        result['telemetry'][f'wheel_{index+1}_margin_nms'] = origin('spacecraft.wheel_limits',
            f'wheel_{index+1}_margin_nms', 'N m s', 'configured_limit_minus_native_momentum')
    for name, unit in execution.telemetry_units.items():
        if name in ('pointing_error_rad', 'angular_rate_margin_rad_s') or name in {
                f'anti_{body}_margin_deg' for body in ('earth', 'sun', 'moon')} or name in {
                f"shield_{item['name']}_margin_deg" for item in execution.schedule.scenario.config.get('orientation', {}).get('shield_face_constraints', [])}:
            result['telemetry'][name] = origin('spacecraft.geometry_checks', name, unit, 'native_samples_and_configured_limits')
    for name in ('time_s', 'end_s'):
        result['telemetry'][name] = origin('L3.clock', name, 's', 'sample_time')
    for name, unit in execution.metric_units.items():
        if name in ('missed_locked_goals', 'missed_critical_goals', 'missed_locked_critical_goals'):
            producer, fidelity = 'spacecraft.command_completion', 'requested_goals_and_confirmed_L3_commands'
        elif name in ('total_slew_time_s', 'dump_count', 'idle_time_s', 'calibration_time_s',
                    'calibration_transition_time_s', 'calibration_overhead_s'):
            producer, fidelity = 'spacecraft.execution_schedule', 'scheduled_intervals_of_successful_L3'
        elif name in ('maximum_wheel_momentum_fraction',) or name.startswith('minimum_wheel_'):
            producer, fidelity = 'spacecraft.wheel_limits', 'native_sample_extrema_and_initial_state'
        elif name in ('fuel_used_kg', 'minimum_propellant_reserve_margin_kg'):
            producer, fidelity = 'spacecraft.resources.propellant', resources.get('propellant_kg', {}).get('fidelity', 'unavailable')
        elif name in ('generated_bytes', 'recorded_bytes', 'downlinked_bytes', 'downlinked_generated_fraction',
                      'downlink_a_bytes', 'downlink_b_bytes', 'downlink_input_bytes', 'downlinked_input_fraction',
                      'terminal_memory_bytes', 'minimum_battery_charge_ah', 'minimum_battery_reserve_margin_ah',
                      'minimum_memory_free_bytes', 'minimum_normalized_resource_margin'):
            producer, fidelity = 'spacecraft.resource_summary', 'configured_resource_model_reduction'
        else:
            from mission_planner.errors import PlannerError
            raise PlannerError('LABEL_SOURCE_INVALID', 'Новая метрика требует явного физического источника', metric=name)
        result['execution'][name] = origin(producer, name, unit, fidelity)
    return result
