"""L3 spacecraft/svlbi, Training §18: явные производители физических labels.

SOAP отвечает за орбиту/ориентацию/маховики/тягу. Ресурсное ядро отдельно
считает электричество, запись/FIFO, потоки данных и заданный тепловой узел.
Здесь только паспорт уже полученных величин, без вычисления новой физики.
"""

import json

from planner.plugins.twin.label_sources import empty_sources, origin, state_field
from planner.plugins.twin.spacecraft.telemetry.units import NATIVE_FIELDS, RESOURCE_FIELDS, _orientation_margins


def resource_origins(state):
    """Тип топлива и калибровка тепла берутся из фактического результата L3."""
    result = {}
    fidelity = {
        'thermal': state.get('thermal_status', 'not_modeled'),
        'formatter': state.get('formatter_power_status', 'configured'),
        'solar': state.get('solar_illumination_model', 'configured'),
    }
    for name, (component, unit) in RESOURCE_FIELDS.items():
        result[name] = origin('spacecraft.resources.' + component, name, unit, fidelity.get(component, 'configured_model'))
    if state.get('propellant_source') in ('soap_native', 'explicit_flow_profile'):
        result['propellant_kg'] = origin('spacecraft.resources.propellant', 'propellant_kg', 'kg',
            'initial_mass_minus_native_SOAP_consumption' if state['propellant_source'] == 'soap_native' else 'explicit_flow_profile')
    return result


def sources(execution):
    """Состояние, метрики и telemetry объявляются отдельно; IDs/индексы не экспортируются."""
    result = empty_sources()
    telemetry = result['telemetry']
    state = execution.final_state
    resource = state.get('resources', {})
    resources = resource_origins(resource)
    for name, descriptor in resources.items():
        state_field(result['state'], state, ['resources', name], descriptor)
    if resource.get('propellant_kg') is not None and 'propellant_kg' not in resources:
        # При abort в t=0 monitor публикует заданное начальное состояние.
        if state.get('time_s') == 0 and state.get('routine_termination') is not None:
            state_field(result['state'], state, ['resources', 'propellant_kg'],
                origin('snapshot.initial_state', 'propellant_kg', 'kg', 'configured_initial_value'))
        else:
            from planner.errors import PlannerError
            raise PlannerError('PROPELLANT_SOURCE_REQUIRED', 'Для остатка топлива нужен явный propellant_source')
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
    for name, unit in NATIVE_FIELDS.items():
        table = 'ephemeris' if name.startswith(('coord_', 'vel_', 'quat_')) else 'telemetry'
        telemetry[name] = origin('SOAP', f'{table}.{name}', unit, 'native_sample')
    telemetry.update(resources)
    # Режимы formatter и происхождение solar/thermal могут меняться по трассе.
    # Источник min/max нельзя приписать только последнему отсчёту.
    fidelities = {}
    for row in execution.telemetry:
        if row.get('table') in ('telemetry', 'ephemeris'):
            continue
        for name, descriptor in resource_origins(row).items():
            if row.get(name) is not None:
                fidelities.setdefault(name, set()).add(descriptor['fidelity'])
                telemetry.setdefault(name, descriptor)
    for name, values in fidelities.items():
        telemetry[name] = {**telemetry[name],
            'fidelity': next(iter(values)) if len(values) == 1 else 'mixed:' + json.dumps(sorted(values))}
    for index in range(len(execution.schedule.snapshot.config['wheel_momentum_limits_nms'])):
        telemetry[f'rw_{index+1}'] = origin('SOAP', f'telemetry.rw_{index+1}', 'N m s', 'native_sample')
        telemetry[f'wheel_{index+1}_margin_nms'] = origin('spacecraft.wheel_limits',
            f'wheel_{index+1}_margin_nms', 'N m s', 'configured_limit_minus_native_momentum')
    orientation = execution.schedule.snapshot.config.get('orientation', {})
    geometry = {'pointing_error_rad', 'angular_rate_margin_rad_s', *_orientation_margins(orientation)}
    for name, unit in execution.telemetry_units.items():
        if name in geometry:
            telemetry[name] = origin('spacecraft.geometry_checks', name, unit, 'native_samples_and_configured_limits')
    for name in ('time_s', 'end_s'):
        telemetry[name] = origin('L3.clock', name, 's', 'sample_time')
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
            from planner.errors import PlannerError
            raise PlannerError('LABEL_SOURCE_INVALID', 'Новая метрика требует явного физического источника', metric=name)
        result['execution'][name] = origin(producer, name, unit, fidelity)
    return result
