"""Явные часы транспорта: общий получатель либо отдельные маршруты станций."""

from mission_planner.errors import PlannerError
from mission_planner.plugins.parameters import ParameterRegistry

ROUTED_CLOCK = 'station_receiver_constant_delays'


def _resolved_clock(scenario, receiver_id, parameter):
    """Прочитать одну явно заданную длительность транспорта в секундах."""
    result = {'configured': True, 'status': 'UNKNOWN', 'receiver_id': receiver_id,
              'latency_s': None, 'reason': 'parameter_registry_missing', 'model': 'constant_delay'}
    raw = scenario.config.get('parameter_registry')
    if raw is None:
        return result
    registry = ParameterRegistry.from_dict(raw)
    try:
        record = registry.get(parameter)
        value = record.require_value('s')
    except PlannerError as error:
        if error.code not in ('PARAMETER_NOT_FOUND', 'PARAMETER_VALUE_UNKNOWN', 'PARAMETER_SOURCE_UNKNOWN'):
            raise
        return result | {'reason': error.code, 'registry_hash': registry.content_hash}
    if value < 0:
        raise PlannerError('DELIVERY_CLOCK_INVALID', 'Длительность транспорта не может быть отрицательной')
    return result | {'status': 'VALID', 'latency_s': value, 'reason': None, 'registry_hash': registry.content_hash,
                     'parameter_id': record.parameter_id, 'source_kind': record.source_kind,
                     'source_ref': record.source_url_or_ref}


def station_clock(clock, station_id):
    """Выбрать объявленный маршрут станции; неизвестное направление не угадывается."""
    if clock.get('model') != ROUTED_CLOCK:
        return dict(clock)
    return dict(clock['routes'].get(station_id, {'configured': False, 'status': 'UNKNOWN',
        'receiver_id': None, 'latency_s': None, 'reason': 'station_route_missing'}))


def delivery_clock(scenario):
    """Missing clock/latency stays unknown; no implicit instantaneous delivery.

    Общие часы применяются ко всем потокам. Адресный вариант сохраняет
    получателя и свой параметр длительности транспорта для каждой станции.
    Это не решатель распространения сигнала и не радиочастотный бюджет.
    """
    definition = scenario.config['resources']['storage'].get('delivery_clock')
    result = {'configured': definition is not None, 'status': 'UNKNOWN', 'receiver_id': None,
              'latency_s': None, 'reason': 'delivery_clock_not_configured', 'model': None}
    if definition is None:
        return result
    if isinstance(definition, dict) and definition.get('model') == ROUTED_CLOCK:
        routes = definition.get('routes')
        if (set(definition) != {'model', 'routes'} or not isinstance(routes, dict) or not routes or
                any(not isinstance(key, str) or not key.strip() or not isinstance(row, dict) or
                    set(row) != {'receiver_id', 'latency_parameter'} or
                    any(not isinstance(row[field], str) or not row[field].strip()
                        for field in ('receiver_id', 'latency_parameter')) for key, row in routes.items())):
            raise PlannerError('DELIVERY_CLOCK_INVALID', 'Нужны маршруты station_id → receiver_id/latency_parameter')
        return result | {'model': ROUTED_CLOCK, 'status': 'ROUTED', 'reason': None,
                         'routes': {station: _resolved_clock(scenario, row['receiver_id'], row['latency_parameter'])
                                    for station, row in routes.items()}}
    if (not isinstance(definition, dict) or set(definition) != {'model', 'receiver_id', 'latency_parameter'}
            or definition['model'] != 'common_receiver_constant_delay'
            or any(not isinstance(definition[key], str) or not definition[key].strip() for key in ('receiver_id', 'latency_parameter'))):
        raise PlannerError('DELIVERY_CLOCK_INVALID', 'Нужны model, receiver_id и ссылка latency_parameter')
    return _resolved_clock(scenario, definition['receiver_id'], definition['latency_parameter']) | {'model': definition['model']}
