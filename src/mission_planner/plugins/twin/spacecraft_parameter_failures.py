"""L3 spacecraft/svlbi: условная covariance физических входов SOAP.

Выборку и перевод единиц выполняет общий parameter_sampling. Этот модуль
определяет только область применимости и отделяет случайное воздействие от
детерминированных событий. Распределение является входом инженера проекта.
"""

from mission_planner.errors import PlannerError
from mission_planner.plugins.twin.parameter_sampling import validate_distribution

KIND = 'SOAP_model_parameter_perturbation'


def distribution(fault):
    """Только физические входы, которые действительно читает текущий SOAP adapter."""
    if not isinstance(fault, dict) or set(fault) != {'type', 'parameters', 'parameter_covariance'} or fault['type'] != KIND:
        raise PlannerError('SOAP_PARAMETER_FAULT_INVALID', 'Нужны type, parameters и parameter_covariance')
    result = {key: fault[key] for key in ('parameters', 'parameter_covariance')}
    validate_distribution(result)
    if not result['parameters']:
        raise PlannerError('SOAP_PARAMETER_FAULT_INVALID', 'Укажите хотя бы один физический вход SOAP')
    for parameter in result['parameters']:
        path = parameter['path']
        body = (isinstance(path, list) and len(path) >= 3 and path[:2] == ['soap_payload', 'spacecraft']
                and path[2] in ('mass', 'inertia_tensor', 'angular_velocity'))
        actuator = (isinstance(path, list) and len(path) >= 5 and path[:2] == ['soap_payload', 'control_systems']
                    and path[2] in ('reaction_wheels', 'pulse_engines') and path[3] == 'parameters')
        if not (body or actuator):
            raise PlannerError('SOAP_PARAMETER_FAULT_INVALID', 'Нужен вход массы/инерции/начальной скорости или исполнительного устройства SOAP', path=path)
    return result


def sampling_override(scenario, stratum):
    """Полная условная Gaussian-модель этой страты; остальные отказы сохраняются."""
    faults = stratum.get('failures', [])
    selected = [fault for fault in faults if isinstance(fault, dict) and fault.get('type') == KIND]
    if not selected:
        return None
    if len(selected) != 1:
        raise PlannerError('SOAP_PARAMETER_FAULT_INVALID', 'Задайте одну совместную covariance вместо нескольких независимых предположений')
    if scenario.config.get('past_until_s', 0.) > 0:
        raise PlannerError('SOAP_PARAMETER_FAULT_INVALID', 'Возмущение начального физического состояния не переписывает исполненное прошлое')
    return {'distribution': distribution(selected[0]), 'failures': [fault for fault in faults if fault is not selected[0]]}
