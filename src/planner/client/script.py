"""Чтение опубликованных расчётов в автономном скрипте проекта."""

import json
import os
from pathlib import Path

from planner.domain.content import content_fields, digest, schema_fields
from planner.errors import PlannerError
from planner.storage.payloads import PAYLOAD_FIELDS


def _read(path, ref):
    raw = Path(path).read_bytes()
    if len(raw) != ref['size_bytes'] or digest(raw) != ref['sha256']:
        raise PlannerError('JOB_INPUT_CHANGED', 'Содержимое входа скрипта изменилось')
    return json.loads(raw)


def read_result(name):
    """Вернуть JSON выбранного расчёта вместе с его внешними полями, без запроса к серверу."""
    path = os.environ.get('APS_SCRIPT_CONTEXT')
    if not path:
        raise PlannerError('SCRIPT_INPUT_REQUIRED', 'Запустите скрипт в проекте с выбранными результатами')
    context = json.loads(Path(path).read_bytes())
    if name not in context.get('results', {}):
        raise PlannerError('SCRIPT_INPUT_FORBIDDEN', 'Результат не выбран для этого скрипта', name=name)
    paths = context['results'][name]['payloads']

    def restore(value):
        if isinstance(value, list):
            for item in value:
                restore(item)
        elif isinstance(value, dict):
            if value.get('payload_refs'):
                fields = content_fields(value) or PAYLOAD_FIELDS.get(value.get('type'), ())
                for field, ref in value.pop('payload_refs').items():
                    if field not in fields or ref['sha256'] not in paths:
                        raise PlannerError('SCRIPT_INPUT_FORBIDDEN', 'Поле не закреплено за результатом', field=field)
                    value[field] = _read(paths[ref['sha256']], ref)
            opaque = schema_fields(value)
            for key, item in value.items():
                if key not in opaque:
                    restore(item)

    ref = context['input_refs'][name]
    result = _read(context['inputs'][name], ref)
    if ref['role'] != 'script-output':
        restore(result)
    return result
