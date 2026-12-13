"""Явные часы транспорта: общий получатель либо отдельные маршруты станций."""

from planner.errors import PlannerError
from planner.plugins.parameters import ParameterRegistry

ROUTED_CLOCK = 'station_receiver_constant_delays'


def _resolved_clock(route, registry, registry_hash):
    """Прочитать одну явно заданную длительность транспорта в секундах."""
    result = {'configured': True, 'status': 'UNKNOWN', 'receiver_id': route['receiver_id'],
              'latency_s': None, 'reason': 'parameter_registry_missing', 'model': 'constant_delay'}
    if registry is None:
        return result
    result['registry_hash'] = registry_hash
    try:
        record = registry.get(route['latency_parameter'])
        value = record.require_value('s')
    except PlannerError as error:
        if error.code not in ('0856_PARAMETER_NOT_FOUND', '0868_PARAMETER_VALUE_UNKNOWN', '0865_PARAMETER_SOURCE_UNKNOWN'):
            raise
        return result | {'reason': error.code}
    if value < 0:
        raise PlannerError('DELIVERY_CLOCK_INVALID', 'Длительность транспорта не может быть отрицательной')
    return result | {'status': 'VALID', 'latency_s': value, 'reason': None,
                     'parameter_id': record.parameter_id, 'source_kind': record.source_kind,
                     'source_ref': record.source_url_or_ref}


def station_clock(clock, station_id):
    """Выбрать объявленный маршрут станции; неизвестное направление не угадывается."""
    if clock.get('model') != ROUTED_CLOCK:
        return dict(clock)
    return dict(clock['routes'].get(station_id, {'configured': False, 'status': 'UNKNOWN',
        'receiver_id': None, 'latency_s': None, 'reason': 'station_route_missing'}))


def delivery_clock(scenario, *, registry=None):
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
    routed = isinstance(definition, dict) and definition.get('model') == ROUTED_CLOCK
    if routed:
        routes = definition.get('routes')
        if (set(definition) != {'model', 'routes'} or not isinstance(routes, dict) or not routes or
                any(not isinstance(key, str) or not key.strip() or not isinstance(row, dict) or
                    set(row) != {'receiver_id', 'latency_parameter'} or
                    any(not isinstance(row[field], str) or not row[field].strip()
                        for field in ('receiver_id', 'latency_parameter')) for key, row in routes.items())):
            raise PlannerError('DELIVERY_CLOCK_INVALID', 'Нужны маршруты station_id, receiver_id/latency_parameter')
    elif (not isinstance(definition, dict) or set(definition) != {'model', 'receiver_id', 'latency_parameter'}
            or definition['model'] != 'common_receiver_constant_delay'
            or any(not isinstance(definition[key], str) or not definition[key].strip() for key in ('receiver_id', 'latency_parameter'))):
        raise PlannerError('DELIVERY_CLOCK_INVALID', 'Нужны model, receiver_id и ссылка latency_parameter')
    if registry is None and (raw := scenario.config.get('parameter_registry')) is not None:
        registry = ParameterRegistry.from_dict(raw)
    registry_hash = registry.content_hash if registry is not None else None
    if routed:
        return result | {'model': ROUTED_CLOCK, 'status': 'ROUTED', 'reason': None,
                         'routes': {key: _resolved_clock(row, registry, registry_hash) for key, row in routes.items()}}
    return _resolved_clock(definition, registry, registry_hash) | {'model': definition['model']}
