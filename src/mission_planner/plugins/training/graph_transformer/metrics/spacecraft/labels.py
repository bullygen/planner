"""Training §17, spacecraft/svlbi: сводка полученных L3 outcomes, без новой физики.

Native OutputInfo отделён от подтверждения исполнения составным twin.
АКБ/память/тепло остаются в physical_outcome.resources, не в выходе SOAP.
"""

import math
from copy import deepcopy


def rollout_summary(execution, native, action_outcomes, artifacts):
    """Один проход по готовой телеметрии; неизвестное не подменяется нулём.

При ошибке постобработки execution может содержать только provenance.
Доступный native отсчёт тогда остаётся диагностикой, без L3 success label.
"""
    final = getattr(execution, 'final_state', {})
    feedback = getattr(execution, 'feedback', None)
    native_final = native.get('final_state', {})
    # Abort обрезает прогноз после завершённого batch SOAP. Нельзя выдать
    # конец полного native run за состояние в момент прекращения прогноза.
    state = final if hasattr(execution, 'final_state') else native_final
    orbit = {key: deepcopy(state.get(key)) for key in ('time', 'time_s', 'position_km', 'velocity_km_s')}
    at_s = state.get('time_s')
    sample = state.get('state_samples', {}).get('soap_ephemeris', {})
    if at_s is not None and sample.get('time_s') == at_s:
        for name, prefix in (('position_km', 'coord_'), ('velocity_km_s', 'vel_')):
            if all(prefix + axis in sample for axis in 'xyz'):
                orbit[name] = [sample[prefix + axis] for axis in 'xyz']
    minima = {}
    for row in getattr(execution, 'telemetry', ()):
        if row.get('table') != 'telemetry':
            continue
        for key, value in row.items():
            if (key.startswith('wheel_') and key.endswith('_margin_nms')
                    and isinstance(value, (float, int)) and not isinstance(value, bool) and math.isfinite(value)):
                minima[key] = min(minima.get(key, value), value)
    return {'schema_version': 'spacecraft-rollout-summary-1.0',
            'simulation_success': getattr(execution, 'success', None),
            'native_result': {key: native.get(key) for key in ('ok', 'status', 'run_id', 'request_id')},
            'native_final_state': deepcopy(native_final),
            'final_orbit': orbit if any(value is not None for value in orbit.values()) else None,
            'final_quaternion_wxyz': deepcopy(state.get('quaternion_wxyz')),
            'routine_termination': deepcopy(state.get('routine_termination')),
            'angular_velocity_body_rad_s': deepcopy(final.get('angular_velocity_body_rad_s')),
            'wheel_momenta_nms': deepcopy(final.get('wheel_momenta_nms')),
            'minimum_wheel_margins_nms': minima or None,
            'momentum_dumps': deepcopy(final.get('momentum_dumps')),
            'realized_durations': deepcopy(feedback.realized_durations) if feedback is not None else None,
            'telemetry_violations': [item.to_dict() for item in feedback.violations] if feedback is not None else None,
            'executed_action_ids': [item.name for item in execution.executed_actions]
                                   if hasattr(execution, 'executed_actions') else None,
            'action_outcomes': action_outcomes,
            'artifacts': deepcopy(artifacts),
            'label_source': {
                'final_orbit': 'L3: last_available_SOAP_ephemeris_at_forecast_boundary',
                'final_quaternion_wxyz': 'L3: last_available_SOAP_ephemeris_at_forecast_boundary',
                'angular_velocity_body_rad_s': 'SOAP.telemetry: omega_xyz',
                'wheel_momenta_nms': 'SOAP.telemetry: rw_i',
                'minimum_wheel_margins_nms': 'L3: configured_limits_minus_abs_SOAP_rw_i; sampled_minimum',
                'momentum_dumps': 'L3: native_telemetry_and_recovery_checks',
                'realized_durations': 'L3.DynamicConstraintFeedback: repair_duration_requirements',
                'telemetry_violations': 'L3: native_geometry_pointing_resources_and_dependencies',
                'executed_action_ids': 'L3: confirmed_actions',
                'simulation_success': 'L3: composite_twin_success',
                'action_outcomes': 'SOAP.OutputInfo: full_native_batch; not_science_acceptance'},
            'scope': 'reported_results_only; incomplete_native_state_is_not_a_success_certificate'}
