"""Transport for ordered configurations produced by ordinary user Python."""

import json

from planner.errors import PlannerError
from aps_app.scripts.spec import validate_json_output

FORMAT = 'aps-prepared-configurations-1.0'
MAX_BYTES = 4 * 1024**2
SCHEMA = {'type': 'object', 'required': ['format_id', 'entities'], 'additionalProperties': False,
    'properties': {'format_id': {'const': FORMAT}, 'entities': {'type': 'array', 'minItems': 1, 'maxItems': 256,
        'items': {'type': 'object', 'required': ['type', 'name'],
            'properties': {'type': {'type': 'string'}, 'name': {'type': 'string', 'minLength': 1}}}},
        'bindings': {'type': 'object', 'additionalProperties': {'type': 'string', 'minLength': 1}},
        'collections': {'type': 'object'}}}


def document(raw):
    if len(raw) > MAX_BYTES:
        raise PlannerError('PREPARATION_LIMIT', 'Снимок превышает 4 MiB; большие данные передавайте ArtifactRef')
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError('duplicate key')
            result[key] = value
        return result
    try:
        value = json.loads(raw, object_pairs_hook=unique)
    except (ValueError, UnicodeError, RecursionError) as error:
        raise PlannerError('PREPARATION_INVALID', 'Нужен однозначный UTF-8 JSON снимка') from error
    validate_json_output(value, SCHEMA)
    from planner.operations.workflow import Configure
    allowed = Configure.configurable_types()
    names = set()
    for row in value['entities']:
        if row['type'] not in allowed or row['name'] == 'metadata':
            raise PlannerError('CONFIG_TYPE_FORBIDDEN', 'Снимок содержит только конфигурации, не результаты расчёта или служебные metadata')
        if row['name'] in names:
            raise PlannerError('PREPARATION_DUPLICATE', 'Имена подготовленных конфигураций должны различаться')
        names.add(row['name'])
    if any(name not in names for name in value.get('bindings', {}).values()):
        raise PlannerError('PREPARATION_BINDINGS', 'Логический выход должен указывать на объект этого снимка')
    return value


def decode(raw):
    return document(raw)['entities']
