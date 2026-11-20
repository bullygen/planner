"""Portable script declarations. Validation reads metadata and never executes Python."""

import ast
import json
import re
from copy import deepcopy
from pathlib import PurePosixPath

from jsonschema import Draft202012Validator
from referencing import Registry

from aps_app.workspaces.git import MAX_FILE, MAX_FILES, MAX_TREE, file_path
from planner.domain import ArtifactRef, DataProduct
from planner.errors import PlannerError
from planner.storage.local_project_store import json_bytes

FORMAT = 'aps-script-1.0'
BUNDLE = 'aps-code-bundle-1.0'
RESULT = 'aps-script-result-1.0'
MAX_OUTPUT = 64 * 1024**2
MAX_DISK = 512 * 1024**2
MAX_LOG = 4 * 1024**2


def file_tree(paths):
    names = set(paths)
    if any(str(parent) in names for name in names for parent in PurePosixPath(name).parents):
        raise PlannerError('SCRIPT_PATH_CONFLICT', 'Путь не может быть одновременно файлом и каталогом')


def reference(value):
    try:
        ref = ArtifactRef.from_dict(value)
        if ref.to_dict() != value or ref.relative_path != f'objects/sha256/{ref.sha256[:2]}/{ref.sha256}':
            raise ValueError('nonportable reference')
        return ref
    except (TypeError, ValueError, KeyError) as error:
        raise PlannerError('SCRIPT_INPUT_INVALID', 'Нужен канонический content-addressed ArtifactRef') from error


def output_schema(value):
    """Bound schema work and disallow regex, recursion and external resolution in collectors."""
    if not isinstance(value, (dict, bool)) or len(json_bytes(value)) > 32768:
        raise PlannerError('SCRIPT_SCHEMA_INVALID', 'Схема выхода ограничена 32 KiB')
    allowed = {'type', 'properties', 'required', 'additionalProperties', 'items', 'prefixItems', 'minItems', 'maxItems',
        'minimum', 'maximum', 'exclusiveMinimum', 'exclusiveMaximum', 'multipleOf', 'minLength', 'maxLength',
        'enum', 'const', 'title', 'description'}
    def check(schema, depth=0):
        if isinstance(schema, bool):
            return
        if not isinstance(schema, dict) or depth > 16 or set(schema) - allowed:
            raise PlannerError('SCRIPT_SCHEMA_INVALID', 'Неподдержанная или слишком глубокая схема выхода')
        if (len(schema.get('properties', {})) > 128 or len(schema.get('enum', [])) > 32
                or any(len(json_bytes(item)) > 1024 for item in schema.get('enum', []))
                or 'const' in schema and len(json_bytes(schema['const'])) > 1024):
            raise PlannerError('SCRIPT_SCHEMA_INVALID', 'Превышен предел сложности схемы metadata')
        for child in schema.get('properties', {}).values():
            check(child, depth + 1)
        for key in ('items', 'additionalProperties'):
            if key in schema:
                check(schema[key], depth + 1)
        for child in schema.get('prefixItems', []):
            check(child, depth + 1)
    try:
        Draft202012Validator.check_schema(value)
        check(value)
    except PlannerError:
        raise
    except Exception as error:
        raise PlannerError('SCRIPT_SCHEMA_INVALID', 'Некорректная JSON Schema выхода') from error


def validate_spec(subject, context):
    if not isinstance(subject, DataProduct) or subject.format_id != FORMAT:
        raise PlannerError('SCRIPT_INPUT_INVALID', 'Нужен DataProduct с объявлением скрипта')
    logical = context.materialize(subject) if context is not None else subject
    value = deepcopy(logical.data)
    if not isinstance(value, dict) or set(value) != {'code_ref', 'entrypoint', 'argv', 'environment', 'inputs', 'outputs', 'seed', 'network', 'disk_bytes', 'log_bytes'}:
        raise PlannerError('SCRIPT_INPUT_INVALID', 'Неполное объявление скрипта')
    reference(value['code_ref'])
    if not isinstance(value['entrypoint'], str) or not file_path(value['entrypoint']).endswith('.py'):
        raise PlannerError('SCRIPT_ENTRYPOINT_INVALID', 'Entry point должен быть .py файлом внутри code bundle')
    if (not isinstance(value['argv'], list) or len(value['argv']) > 64
            or any(not isinstance(arg, str) or '\0' in arg or len(arg.encode()) > 4096 for arg in value['argv'])):
        raise PlannerError('SCRIPT_ARGUMENTS_INVALID', 'Нужен ограниченный список строк argv без NUL')
    env = value['environment']
    if (not isinstance(env, dict) or len(env) > 32 or any(not isinstance(key, str) or not re.fullmatch('APS_USER_[A-Z0-9_]{1,64}', key)
            or not isinstance(item, str) or '\0' in item or len(item.encode()) > 4096 for key, item in env.items())):
        raise PlannerError('SCRIPT_ENVIRONMENT_INVALID', 'Разрешены только явные переменные APS_USER_*')
    if (type(value['seed']) is not int or not 0 <= value['seed'] < 2**32 or value['network'] != 'none'
            or type(value['disk_bytes']) is not int or not 1024**2 <= value['disk_bytes'] <= MAX_DISK
            or type(value['log_bytes']) is not int or not 1024 <= value['log_bytes'] <= MAX_LOG):
        raise PlannerError('SCRIPT_POLICY_INVALID', 'Нужны seed, network=none и ограниченные disk/log budgets')
    inputs, outputs = value['inputs'], value['outputs']
    if (not isinstance(inputs, dict) or len(inputs) > 64 or not isinstance(outputs, dict) or not 1 <= len(outputs) <= 64):
        raise PlannerError('SCRIPT_INPUT_INVALID', 'Нужны именованные входы и непустой манифест выходов')
    for name, ref in inputs.items():
        file_path(name)
        reference(ref)
    for name, row in outputs.items():
        file_path(name)
        if name in {'log/stdout', 'log/stderr'}:
            raise PlannerError('SCRIPT_OUTPUT_INVALID', 'Имя выхода зарезервировано для журнала')
        if (not isinstance(row, dict) or set(row) != {'path', 'media_type', 'max_bytes', 'json_schema'}
                or not isinstance(row['media_type'], str) or not re.fullmatch(r'[a-z0-9.+-]+/[a-z0-9.+-]+', row['media_type'])
                or type(row['max_bytes']) is not int or not 1 <= row['max_bytes'] <= MAX_OUTPUT):
            raise PlannerError('SCRIPT_OUTPUT_INVALID', 'Некорректное объявление выхода')
        file_path(row['path'])
        if row['media_type'] == 'application/json':
            if row['max_bytes'] > 1024**2:
                raise PlannerError('SCRIPT_OUTPUT_LIMIT', 'JSON metadata ограничены 1 MiB; большие массивы сохраняются отдельными бинарными выходами')
            output_schema(row['json_schema'])
        elif row['json_schema'] is not None:
            raise PlannerError('SCRIPT_SCHEMA_INVALID', 'JSON Schema применяется только к application/json')
    if len({row['path'] for row in outputs.values()}) != len(outputs):
        raise PlannerError('SCRIPT_OUTPUT_INVALID', 'Выходные пути должны различаться')
    file_tree(row['path'] for row in outputs.values())
    if sum(row['max_bytes'] for row in outputs.values()) + value['log_bytes'] > value['disk_bytes']:
        raise PlannerError('SCRIPT_POLICY_INVALID', 'Объявленные выходы/логи превышают disk budget')
    json_bytes(value)
    return value


def load_bundle(store, project, code_ref):
    ref = reference(code_ref)
    if ref.size_bytes > 1024**2:
        raise PlannerError('SCRIPT_BUNDLE_LIMIT', 'Манифест code bundle превышает 1 MiB')
    value = json.loads(store.read_artifact(project, ref))
    if (not isinstance(value, dict) or set(value) != {'format_id', 'files'} or value['format_id'] != BUNDLE
            or not isinstance(value['files'], dict) or not 1 <= len(value['files']) <= MAX_FILES):
        raise PlannerError('SCRIPT_BUNDLE_INVALID', 'Нужен манифест code bundle известной версии')
    for path, item in value['files'].items():
        file_path(path)
        if reference(item).size_bytes > MAX_FILE:
            raise PlannerError('SCRIPT_BUNDLE_LIMIT', 'Файл кода превышает 512 KiB')
    if sum(item['size_bytes'] for item in value['files'].values()) > MAX_TREE:
        raise PlannerError('SCRIPT_BUNDLE_LIMIT', 'Дерево кода превышает 8 MiB')
    file_tree(value['files'])
    return value


def validate_program(subject, attributes, context):
    value = validate_spec(subject, context)
    if context is None or context.artifact_store is None:
        raise PlannerError('SCRIPT_INPUT_REQUIRED', 'Проверка требует разрешённый ProjectStore')
    store, project = context.artifact_store, context.project.name
    bundle = load_bundle(store, project, value['code_ref'])
    if value['entrypoint'] not in bundle['files']:
        raise PlannerError('SCRIPT_ENTRYPOINT_INVALID', 'Entry point отсутствует в code bundle')
    for ref in [*bundle['files'].values(), *value['inputs'].values()]:
        store.artifact_path(project, reference(ref))
    try:
        text = store.read_artifact(project, reference(bundle['files'][value['entrypoint']])).decode('utf-8')
        ast.parse(text)
    except (UnicodeError, SyntaxError, RecursionError, ValueError) as error:
        raise PlannerError('SCRIPT_SYNTAX', 'Entry point содержит некорректный Python/UTF-8') from error


def requirements(subject, attributes, context):
    value = validate_spec(subject, context)
    return {'disk_bytes': value['disk_bytes'], 'disk_policy': 'monitored'}


def validate_json_output(value, schema):
    output_schema(schema)
    pending, nodes = [value], 0
    while pending:
        current = pending.pop()
        nodes += 1
        if nodes > 10000:
            raise PlannerError('SCRIPT_OUTPUT_LIMIT', 'JSON metadata превышают предел 10000 узлов')
        if isinstance(current, dict):
            pending.extend(current.values())
        elif isinstance(current, list):
            pending.extend(current)
    try:
        json_bytes(value)
        error = next(Draft202012Validator(schema, registry=Registry()).iter_errors(value), None)
    except Exception as failure:
        raise PlannerError('SCRIPT_OUTPUT_INVALID', 'Некорректный JSON результата') from failure
    if error is not None:
        raise PlannerError('SCRIPT_OUTPUT_SCHEMA', 'Выход не соответствует объявленной схеме', path=list(error.absolute_path))
