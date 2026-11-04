"""Optional explicit common-receiver clock for spacecraft fluid FIFO links."""

from mission_planner.errors import PlannerError
from mission_planner.plugins.parameters import ParameterRegistry


def delivery_clock(scenario):
    """Missing clock/latency stays unknown; no implicit instantaneous delivery.

    This model applies one declared post-transmission delay to a common logical
    receiver of all links. It is not a propagation solver or a link budget.
    """
    definition = scenario.config['resources']['storage'].get('delivery_clock')
    result = {'configured': definition is not None, 'status': 'UNKNOWN', 'receiver_id': None,
              'latency_s': None, 'reason': 'delivery_clock_not_configured', 'model': None}
    if definition is None:
        return result
    if (not isinstance(definition, dict) or set(definition) != {'model', 'receiver_id', 'latency_parameter'}
            or definition['model'] != 'common_receiver_constant_delay'
            or any(not isinstance(definition[key], str) or not definition[key].strip() for key in ('receiver_id', 'latency_parameter'))):
        raise PlannerError('DELIVERY_CLOCK_INVALID', 'Нужны model, receiver_id и ссылка latency_parameter')
    result.update(receiver_id=definition['receiver_id'], model=definition['model'])
    raw = scenario.config.get('parameter_registry')
    if raw is None:
        return result | {'reason': 'parameter_registry_missing'}
    registry = ParameterRegistry.from_dict(raw)
    try:
        record = registry.get(definition['latency_parameter'])
        value = record.require_value('s')
    except PlannerError as error:
        if error.code not in ('PARAMETER_NOT_FOUND', 'PARAMETER_VALUE_UNKNOWN', 'PARAMETER_SOURCE_UNKNOWN'):
            raise
        return result | {'reason': error.code, 'registry_hash': registry.content_hash}
    if value < 0:
        raise PlannerError('DELIVERY_CLOCK_INVALID', 'Задержка не может быть отрицательной')
    return result | {'status': 'VALID', 'latency_s': value, 'reason': None, 'registry_hash': registry.content_hash,
                     'parameter_id': record.parameter_id, 'source_kind': record.source_kind,
                     'source_ref': record.source_url_or_ref}
