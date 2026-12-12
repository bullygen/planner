"""Validate project declarations without loading the editor or resolving saved inputs."""

import json
import keyword
import re
from copy import deepcopy

from aps_app.scripts.spec import validate_inputs
from aps_app.workspaces.source.git import file_path, text_file
from planner.errors import PlannerError
from planner.program_source import valid_parameter_path_part

FORMAT = 'aps-project-code-2.0'
MANIFEST = 'aps-project.json'
IDENTITY = r'[A-Za-z_][A-Za-z0-9_.:-]{0,127}'


def fail(message, code='0947_PROJECT_SOURCE_INVALID'):
    raise PlannerError(code, message)


def identifier(value):
    if not isinstance(value, str) or not value.isidentifier() or keyword.iskeyword(value):
        fail('Нужен явный идентификатор Python')
    return value


def symbol(value):
    if not isinstance(value, str) or value.count(':') != 1:
        fail('Символ задаётся как file.py:function')
    path, name = value.split(':')
    file_path(path); identifier(name)
    if not path.endswith('.py'):
        fail('Символ должен находиться в Python-файле')
    return path, name


def manifest(value):
    if isinstance(value, str):
        try:
            def unique(pairs):
                result = {}
                for key, item in pairs:
                    if key in result: fail('В manifest повторяется ключ')
                    result[key] = item
                return result
            value = json.loads(text_file(value), object_pairs_hook=unique)
        except (ValueError, TypeError, RecursionError):
            fail('Некорректный JSON manifest')
    if (not isinstance(value, dict) or set(value) - {'format_id', 'entrypoint', 'sections', 'parameters', 'dependencies', 'generators', 'data_files', 'physical_worlds'}
            or not {'format_id', 'entrypoint', 'sections'} <= set(value) or value['format_id'] != FORMAT):
        fail('Нужен aps-project-code-2.0 manifest')
    symbol(value['entrypoint'])
    sections = value['sections']
    if not isinstance(sections, dict) or 'program' not in sections or set(sections) - {'inputs', 'world', 'goals', 'project', 'program', 'analysis'}:
        fail('Нужны объявленные роли проекта и program')
    for role, row in sections.items():
        if not isinstance(row, dict) or 'symbol' not in row:
            fail('Роль должна указывать конкретную функцию')
        symbol(row['symbol'])
        if role == 'program':
            if set(row) - {'symbol', 'projection', 'planner_parameter', 'project_parameter', 'inputs', 'region', 'graph_name', 'profile', 'graph_metadata'}:
                fail('Неизвестные поля роли program')
            if row.get('projection') != 'regions': fail('Программа использует явные regions')
            planner, project = identifier(row.get('planner_parameter')), identifier(row.get('project_parameter'))
            if planner == project: fail('Параметры planner/project должны различаться')
            if not isinstance(row.get('inputs'), dict): fail('Нужны явные привязки inputs')
            for alias, binding in row['inputs'].items():
                identifier(alias)
                if (alias in {planner, project} or not isinstance(binding, dict) or set(binding) - {'entity', 'prepared'}
                        or not isinstance(binding.get('entity'), str) or not binding['entity']):
                    fail('Вход связывает имя Python с именем объекта проекта')
            if 'region' in row and (not isinstance(row['region'], str) or not re.fullmatch(IDENTITY, row['region'])):
                fail('Некорректный ID region')
            extra = row.get('graph_metadata', {})
            if not isinstance(extra, dict) or set(extra) - {'isactive', 'provenance', 'payload_refs'}:
                fail('Неизвестные metadata графа')
        else:
            allowed = {'symbol', 'projection'} | ({'target'} if role == 'goals' else set())
            if role == 'project' and 'versions' in row:
                identifier(row['versions'])
                allowed.add('versions')
            if set(row) - allowed or row.get('projection') not in {'snapshot', 'collection', 'opaque'}:
                fail('Эта роль остаётся snapshot, collection или opaque')
            if row.get('projection') == 'collection':
                target = row.get('target')
                if (not isinstance(target, dict) or set(target) != {'entity', 'path', 'id_field'}
                        or any(not isinstance(target[key], str) or not target[key] for key in target)
                        or not target['path'].startswith('/')):
                    fail('Для коллекции нужны entity/path/id_field')
    owners = validate_generators(value)
    if 'parameters' in value:
        validate_parameters(value['parameters'], owners=owners)
    worlds = value.get('physical_worlds', {})
    if not isinstance(worlds, dict) or set(worlds) - set(sections['program']['inputs']) or any(not isinstance(stem,str) for stem in worlds.values()) or len(set(worlds.values())) != len(worlds):
        fail('Каждый файл мира должен соответствовать отдельному входу графа')
    for stem in worlds.values():
        identifier(stem)
        if stem.startswith('_') or stem == 'main':
            fail('Укажите отдельный модуль мира')
    dependencies = value.get('dependencies', [])
    if not isinstance(dependencies, list) or len(dependencies) > 64:
        fail('dependencies — список не более 64 Python-файлов')
    for path in dependencies:
        file_path(path)
        if not path.endswith('.py'):
            fail('Исходные dependencies должны быть Python-файлами; данные закрепляются как ArtifactRef')
    if len(set(dependencies)) != len(dependencies):
        fail('В dependencies повторяется файл')
    data_files = value.get('data_files', [])
    if not isinstance(data_files, list) or len(data_files) > 64:
        fail('Укажите список файлов входных данных')
    for path in data_files:
        file_path(path)
        if not path.endswith('.json') or path == 'aps-project.json':
            fail('Входные данные проекта хранятся в отдельном JSON-файле')
    if len(set(data_files)) != len(data_files):
        fail('В списке входов повторяется файл')
    return deepcopy(value)


def source_paths(value):
    return declared_paths(manifest(value))


def declared_paths(value):
    """List the sources of a validated project, including editable physical inputs."""
    paths = {symbol(value['entrypoint'])[0], *value.get('dependencies', []), *value.get('data_files', [])}
    for group in ('sections', 'parameters'):
        paths.update(symbol(row['symbol'])[0] for row in value.get(group, {}).values())
    for generator in value.get('generators', {}).values():
        paths.update(generator['files'])
        paths.update(generator.get('data_files', []))
    for stem in value.get('physical_worlds', {}).values():
        paths.update((stem + '.py', stem + '_inputs.json'))
    return sorted(paths)


def generator_error(message, **details):
    raise PlannerError('SOURCE_GENERATOR_INVALID', message, **details)


def validate_generators(description):
    if 'generators' not in description:
        if any('prepared' in row for row in description['sections']['program']['inputs'].values()):
            generator_error('prepared требует объявления generators')
        return None
    generators = description['generators']
    if not isinstance(generators, dict) or not 1 <= len(generators) <= 32:
        generator_error('generators — словарь от 1 до 32 групп исходников')
    parameters = description.get('parameters', {})
    if not isinstance(parameters, dict):
        generator_error('parameters должен быть словарём')
    owners, entrypoints = {}, set()
    for identity, row in generators.items():
        if (not isinstance(identity, str) or not re.fullmatch(IDENTITY, identity) or not isinstance(row, dict)
                or not {'entrypoint', 'files', 'parameters'} <= set(row)
                or set(row) - {'entrypoint', 'files', 'parameters', 'data_files', 'execution'}):
            generator_error('Генератор задаёт ID, entrypoint, files и parameters')
        entrypoint = file_path(row['entrypoint'])
        if not entrypoint.endswith('.py') or entrypoint in entrypoints:
            generator_error('Каждому генератору нужна отдельная Python-точка входа')
        entrypoints.add(entrypoint)
        paths = row['files']
        if not isinstance(paths, list) or not 1 <= len(paths) <= 64:
            generator_error('files — список от 1 до 64 Python-файлов')
        for path in paths:
            file_path(path)
            if not path.endswith('.py'): generator_error('В files генератора допускаются Python-файлы')
        if len(set(paths)) != len(paths) or entrypoint not in paths:
            generator_error('files должен включать entrypoint без повторов')
        data_files = row.get('data_files', [])
        if not isinstance(data_files, list) or len(data_files) > 64:
            generator_error('data_files — список не более 64 небольших текстовых файлов')
        for path in data_files:
            file_path(path)
            if path.endswith('.py') or path == 'aps-project.json':
                generator_error('Python объявляется в files, manifest не является файлом данных')
        if len(set(data_files)) != len(data_files):
            generator_error('В data_files повторяется файл')
        if 'execution' in row:
            validate_execution(row['execution'])
        ids = row['parameters']
        if (not isinstance(ids, list) or len(ids) > 64 or any(not isinstance(key, str) or key not in parameters for key in ids)
                or len(set(ids)) != len(ids)):
            generator_error('parameters генератора перечисляет существующие ID без повторов')
        for key in ids:
            if not isinstance(parameters[key], dict) or symbol(parameters[key].get('symbol'))[0] not in paths:
                generator_error('Файл параметра должен входить в files его генератора', parameter=key)
            owners.setdefault(key, set()).add(identity)
    if set(owners) != set(parameters):
        generator_error('Все параметры должны иметь объявленного генератора')
    for row in description['sections']['program']['inputs'].values():
        if 'prepared' not in row: continue
        prepared = row['prepared']
        if (not isinstance(prepared, dict) or set(prepared) != {'generator', 'binding'}
                or not isinstance(prepared['generator'], str) or prepared['generator'] not in generators
                or not isinstance(prepared['binding'], str) or not prepared['binding']):
            generator_error('prepared связывает вход с generator и логическим binding его выхода')
    return owners


def parameter_error(message, **details):
    raise PlannerError('SOURCE_PARAMETER_INVALID', message, **details)


def validate_parameters(value, *, owners=None):
    if not isinstance(value, dict) or len(value) > 64:
        parameter_error('parameters — словарь не более 64 объявленных параметров')
    targets = []
    for identity, row in value.items():
        if not isinstance(identity, str) or not re.fullmatch(IDENTITY, identity) or not isinstance(row, dict) or set(row) - {'symbol', 'title', 'unit', 'targets', 'overrides'}:
            parameter_error('Нужны стабильный ID и объявление параметра')
        symbol(row.get('symbol'))
        if any(key in row and (not isinstance(row[key], str) or len(row[key]) > 200) for key in ('title', 'unit')):
            parameter_error('Заголовок и единица — короткие строки')
        if not isinstance(row.get('targets', []), list):
            parameter_error('targets должен быть списком')
        selected = row.get('targets', [])
        if 'overrides' in row:
            spec = row['overrides']
            if (selected or not isinstance(spec, dict) or set(spec) != {'binding', 'path', 'id_field'}
                    or not isinstance(spec['id_field'], str) or not spec['id_field']):
                parameter_error('Переопределение коллекции задаёт binding/path/id_field отдельно от targets')
            selected = [{'binding': spec['binding'], 'path': spec['path']}]
        for target in selected:
            if (not isinstance(target, dict) or set(target) != {'binding', 'path'} or not isinstance(target['binding'], str)
                    or not target['binding'] or not isinstance(target['path'], list) or not 1 <= len(target['path']) <= 64
                    or any(not valid_parameter_path_part(item) for item in target['path'])):
                parameter_error('Нужны логический binding и путь поля')
            path = (target['binding'], *target['path'])
            scopes = owners[identity] if owners is not None else {None}
            if any(scopes & old_scopes and (path[:len(old)] == old or old[:len(path)] == path) for old_scopes, old in targets):
                parameter_error('Параметры не могут владеть пересекающимися полями снимка')
            targets.append((scopes, path))


FIELDS = ('argv', 'environment', 'inputs', 'seed')


def validate_execution(value):
    if (not isinstance(value, dict) or set(value) != {*FIELDS, 'runtime_digest'}
            or not isinstance(value['runtime_digest'], str) or not re.fullmatch('[0-9a-f]{64}', value['runtime_digest'])):
        raise PlannerError('SOURCE_GENERATOR_EXECUTION_INVALID', 'execution задаёт argv/environment/inputs/seed и digest утверждённого runtime')
    validate_inputs(value)


def check_bundle_sources(description, bundle):
    declared = set(declared_paths(description))
    missing = sorted(declared - set(bundle['files']))
    explicit_data = any('data_files' in row or 'execution' in row for row in description.get('generators', {}).values())
    untracked = sorted(path for path in bundle['files'] if path not in declared and path != 'aps-project.json'
                       and (path.endswith('.py') or explicit_data))
    if untracked or missing:
        raise PlannerError('SOURCE_PREPARATION_DEPENDENCY',
            'Объявленные исходники проекта должны совпадать с Python-файлами задания подготовки',
            undeclared=untracked, missing=missing)
