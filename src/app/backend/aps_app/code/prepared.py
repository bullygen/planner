"""Transport for ordered configurations produced by ordinary user Python."""

import json

from planner.errors import PlannerError
from aps_app.scripts.spec import validate_json_output

FORMAT = 'aps-prepared-configurations-1.0'
PAGED_FORMAT = 'aps-prepared-configurations-1.1'
MAX_BYTES = 4 * 1024**2
# One of the 64 declared script outputs contains the snapshot header.
MAX_PAGES = 63
PAGE_DECLARATION = {
    'type': 'object', 'additionalProperties': False, 'required': ['target', 'outputs'],
    'properties': {
        'target': {'type': 'array', 'minItems': 2, 'maxItems': 3, 'items': {'type': 'string', 'minLength': 1}},
        'outputs': {'type': 'array', 'minItems': 1, 'maxItems': MAX_PAGES, 'items': {'type': 'string', 'minLength': 1}},
    },
}
PAGE_SCHEMA = {'type': 'array', 'items': {'type': 'object'}}
SCHEMA = {'type': 'object', 'required': ['format_id', 'entities'], 'additionalProperties': False,
    'properties': {'format_id': {'enum': [FORMAT, PAGED_FORMAT]}, 'entities': {'type': 'array', 'minItems': 1, 'maxItems': 256,
        'items': {'type': 'object', 'required': ['type', 'name'],
            'properties': {'type': {'type': 'string'}, 'name': {'type': 'string', 'minLength': 1}}}},
        'bindings': {'type': 'object', 'additionalProperties': {'type': 'string', 'minLength': 1}},
        'collections': {'type': 'object'},
        'collection_pages': {'type': 'array', 'minItems': 1, 'maxItems': MAX_PAGES, 'items': PAGE_DECLARATION}}}


def read_json(raw):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError('duplicate key')
            result[key] = value
        return result
    try:
        return json.loads(raw, object_pairs_hook=unique)
    except (ValueError, UnicodeError, RecursionError) as error:
        raise PlannerError('PREPARATION_INVALID', 'Нужен однозначный UTF-8 JSON снимка') from error


def document(raw, *, read_page=None):
    size = len(raw)
    if size > MAX_BYTES:
        raise PlannerError('PREPARATION_LIMIT', 'Снимок превышает 4 MiB; большие данные передавайте ArtifactRef')
    value = read_json(raw)
    validate_json_output(value, SCHEMA)
    if (value['format_id'] == PAGED_FORMAT) != ('collection_pages' in value):
        raise PlannerError('PREPARATION_INVALID', 'Для страниц нужен формат снимка 1.1 и непустое описание коллекций')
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
    if 'collection_pages' not in value:
        return value
    from planner.client.project_inputs import collection_slot
    used_outputs, used_targets = set(), set()
    for declaration in value['collection_pages']:
        target = tuple(declaration['target'])
        owner, key = collection_slot(value, target)
        if read_page is None or owner[key] or target in used_targets:
            raise PlannerError('PREPARATION_COLLECTION_INVALID', 'Страницы могут заполнять только один пустой список')
        used_targets.add(target)
        ids = set()
        for name in declaration['outputs']:
            if name in used_outputs or len(used_outputs) >= MAX_PAGES:
                raise PlannerError('PREPARATION_COLLECTION_INVALID', 'Выходы страниц должны различаться')
            used_outputs.add(name)
            page_raw = read_page(name)
            size += len(page_raw)
            if size > MAX_BYTES:
                raise PlannerError('PREPARATION_LIMIT', 'Снимок со страницами превышает 4 MiB')
            page = read_json(page_raw)
            validate_json_output(page, PAGE_SCHEMA)
            if target[0] == 'entities':
                for row in page:
                    identity = row.get('id')
                    if not isinstance(identity, str) or not identity or identity in ids:
                        raise PlannerError('COLLECTION_ID_INVALID', 'Строкам мира нужны уникальные непустые ID', output=name)
                    ids.add(identity)
            # The generator manifest supplies the ID field for a collection base.
            # verify_snapshot checks those IDs against the source and the prepared entity.
            owner[key].extend(page)
    return value


def decode(raw):
    return document(raw)['entities']
