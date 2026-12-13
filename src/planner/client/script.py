"""Файлы проекта и опубликованные расчёты для автономных скриптов."""

import json
import os
from pathlib import Path

from planner.domain.content import content_fields, digest, schema_fields
from planner.errors import PlannerError
from planner.storage.local_project_store import file_digest, safe_path
from planner.storage.payloads import PAYLOAD_FIELDS


def _file(name, folder):
    if (not isinstance(name, str) or not name.isprintable() or '\\' in name
            or any(part in ('', '.', '..') or part[1:2] == ':' for part in name.split('/'))):
        raise PlannerError('PATH_UNSAFE', 'Укажите относительное имя файла в проекте')
    location = os.environ.get('APS_SCRIPT_CONTEXT')
    if not location:
        return safe_path(Path.cwd(), f'{folder}/{name}')
    context = json.loads(Path(location).read_bytes())
    if name not in context[folder]:
        raise PlannerError('SCRIPT_INPUT_FORBIDDEN' if folder == 'inputs' else 'SCRIPT_OUTPUT_INVALID',
                           'Файл не объявлен в задании', name=name)
    path = Path(context[folder][name])
    if folder == 'outputs':
        root = Path(location).parent
        if not path.is_relative_to(root / 'outputs'):
            raise PlannerError('PATH_UNSAFE', 'Файл должен находиться в каталоге выходов')
        return safe_path(root, str(path.relative_to(root)))
    ref = context['input_refs'][name]
    if (path.resolve() != path or not path.is_file() or path.stat().st_size != ref['size_bytes']
            or file_digest(path) != ref['sha256']):
        raise PlannerError('JOB_INPUT_CHANGED', 'Содержимое входа скрипта изменилось')
    return path


def input_path(name: str) -> Path:
    """Вернуть путь для чтения из inputs/ в IDE или к закреплённому входу задания."""
    path = _file(name, 'inputs')
    if not path.is_file():
        raise PlannerError('SCRIPT_INPUT_REQUIRED', 'Входной файл не найден', name=name)
    return path


def output_path(name: str) -> Path:
    """Вернуть путь для записи в outputs/ в IDE или в объявленный выход задания."""
    path = _file(name, 'outputs')
    if path.exists() and (not path.is_file() or path.stat().st_nlink != 1):
        raise PlannerError('PATH_UNSAFE', 'Для записи нужен отдельный файл')
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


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
    if ref['role'] == 'script-output' and ref['media_type'] != 'application/json':
        raise PlannerError('SCRIPT_INPUT_INVALID', 'Для двоичного результата используйте input_path(name)')
    result = _read(context['inputs'][name], ref)
    if ref['role'] != 'script-output':
        restore(result)
    return result
