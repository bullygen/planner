"""Static projection of explicitly owned MissionPlanner calls in a Python project.

No import, eval, compilation or function invocation occurs here. Snapshot and
collection builders remain user code; the selected region has one linear control
flow and lowers to the existing MSB PipelineDefinition.
"""

import json
import keyword
import re
from collections import Counter
from copy import deepcopy
from dataclasses import dataclass

import libcst as cst
from libcst.metadata import MetadataWrapper, PositionProvider

from aps_app.code.managed import Budget, comments, expression, literal, source_hash
from aps_app.workspaces.git import file_path, text_file
from planner.domain import EngineProfile, PipelineDefinition
from planner.errors import PlannerError
from planner.workflow import arguments
from planner.domain.content import digest

FORMAT = 'aps-project-code-2.0'
SOURCE_FORMAT = 'aps-project-source-2.0'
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
    from aps_app.code.generators import validate as validate_generators
    owners = validate_generators(value)
    if 'parameters' in value:
        from aps_app.code.parameters import validate
        validate(value['parameters'], owners=owners)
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
    value = manifest(value)
    return sorted({*(name+suffix for name in value.get('physical_worlds', {}).values() for suffix in ('.py', '_inputs.json')), symbol(value['entrypoint'])[0], *(symbol(row['symbol'])[0] for row in value['sections'].values()),
                   *(symbol(row['symbol'])[0] for row in value.get('parameters', {}).values()), *value.get('dependencies', []), *value.get('data_files', []),
                   *(path for row in value.get('generators', {}).values() for path in [*row['files'], *row.get('data_files', [])])})


def module(text):
    text_file(text)
    try:
        result = cst.parse_module(text)
        result.visit(Budget())
        return result
    except PlannerError:
        raise
    except (cst.ParserSyntaxError, cst.CSTValidationError, RecursionError, ValueError):
        fail('Python содержит синтаксическую ошибку', '1299_SOURCE_SYNTAX')


def function(mod, name):
    matches = [node for node in mod.body if isinstance(node, cst.FunctionDef) and node.name.value == name]
    if len(matches) != 1: fail('Нужна одна объявленная функция: ' + name)
    return matches[0]


def _get_item(node, project_name):
    if (isinstance(node, cst.Call) and isinstance(node.func, cst.Attribute)
            and isinstance(node.func.value, cst.Name) and node.func.value.value == project_name
            and node.func.attr.value == 'get_item' and len(node.args) == 1
            and not node.args[0].keyword and not node.args[0].star):
        value = literal(node.args[0].value)
        if isinstance(value, str) and value: return value
    return None


def _value(node, references):
    if isinstance(node, cst.Name) and node.value in references:
        return '@' + references[node.value]
    if isinstance(node, cst.List):
        if any(not isinstance(item, cst.Element) for item in node.elements): fail('Распаковка списка не поддерживается')
        return [_value(item.value, references) for item in node.elements]
    if isinstance(node, cst.Dict):
        result = {}
        for item in node.elements:
            if not isinstance(item, cst.DictElement): fail('Распаковка словаря не поддерживается')
            key = literal(item.key)
            if not isinstance(key, str) or key in result: fail('Нужны уникальные строковые ключи')
            result[key] = _value(item.value, references)
        return result
    value = literal(node)
    return '@' + value if isinstance(value, str) and value.startswith('@') else value


def writes(body):
    """Find visible rebinding without entering unrelated nested function scopes."""
    result = {}
    def target(node):
        if isinstance(node, cst.Name): result.setdefault(node.value, []).append(node)
        elif isinstance(node, (cst.Tuple, cst.List)):
            for element in node.elements:
                if isinstance(element, (cst.Element, cst.StarredElement)): target(element.value)
    class Bindings(cst.CSTVisitor):
        def visit_AssignTarget(self, node): target(node.target)
        def visit_AnnAssign(self, node): target(node.target)
        def visit_AugAssign(self, node): target(node.target)
        def visit_NamedExpr(self, node): target(node.target)
        def visit_For(self, node): target(node.target)
        def visit_AsName(self, node): target(node.name)
        def visit_FunctionDef(self, node): target(node.name); return False
        def visit_ClassDef(self, node): target(node.name); return False
        def visit_Import(self, node):
            for alias in node.names:
                if not alias.asname:
                    name = alias.name
                    while isinstance(name, cst.Attribute): name = name.value
                    target(name)
        def visit_ImportFrom(self, node):
            if isinstance(node.names, cst.ImportStar): fail('Импорт * внутри программы не поддерживается')
            for alias in node.names:
                if not alias.asname: target(alias.name)
    body.visit(Bindings())
    return result


@dataclass
class Step:
    identity: str
    variable: str
    statement: cst.SimpleStatementLine
    call: cst.Call


@dataclass
class ProjectSource:
    manifest: dict
    files: dict
    modules: dict
    path: str
    function: cst.FunctionDef
    region: str
    bounds: tuple
    steps: list
    entity: dict
    bindings: dict
    source_map: dict
    opaque_ranges: list

    @property
    def text(self):
        return self.files[self.path]

    @property
    def bundle_hash(self):
        return digest({'manifest': self.manifest, 'files': self.files})

    def document(self):
        return {'format_id': SOURCE_FORMAT, 'source_text': self.text, 'source_path': self.path,
            'source_hash': source_hash(self.text), 'bundle_hash': self.bundle_hash,
            'entity_hash': digest(self.entity), 'entity': self.entity, 'manifest': self.manifest,
            'files': self.files, 'bindings': self.bindings, 'source_map': self.source_map,
            'opaque_ranges': self.opaque_ranges, 'scope': 'selected_function_region', 'region': self.region}


def parse(value, files, *, graph_name=None):
    description = manifest(value)
    paths = source_paths(description)
    if not isinstance(files, dict) or any(path not in files for path in paths): fail('Не хватает объявленных файлов проекта')
    selected = {path: text_file(files[path]) for path in paths}
    if sum(len(text.encode()) for text in selected.values()) > 4 * 1024**2: fail('Объявленные исходники превышают 4 MiB', '1277_SOURCE_LIMIT')
    world_paths = {name+'.py' for name in description.get('physical_worlds', {}).values()}
    modules = {path: module(text) for path, text in selected.items() if path.endswith('.py') and path not in world_paths}
    for row in [*description['sections'].values(), {'symbol': description['entrypoint']}]:
        path, name = symbol(row['symbol']); function(modules[path], name)
    program = description['sections']['program']; path, name = symbol(program['symbol'])
    mod, text = modules[path], selected[path]
    fn = function(mod, name)
    if fn.decorators or fn.asynchronous or not isinstance(fn.body, cst.IndentedBlock):
        fail('Управляемая программа — обычная функция с отступом без decorators/async')
    parameters = {p.name.value for p in (*fn.params.posonly_params, *fn.params.params, *fn.params.kwonly_params)}
    planner_name, project_name = program['planner_parameter'], program['project_parameter']
    if not {planner_name, project_name} <= parameters: fail('Не совпали параметры функции planner/project')
    positions = MetadataWrapper(mod, unsafe_skip_copy=True).resolve(PositionProvider)
    lines = text.splitlines()
    class Markers(cst.CSTVisitor):
        def __init__(self): self.values = []
        def visit_Comment(self, node):
            if node.value.startswith(('# aps:region ', '# aps:end ', '# aps:node ')):
                point = positions[node].start
                if lines[point.line - 1].strip() != node.value: fail('Метки должны занимать отдельную строку')
                self.values.append((node.value, point.line, point.column))
    markers = Markers(); fn.visit(markers)
    depth = positions[fn.body.body[0]].start.column
    if any(column != depth for _, _, column in markers.values): fail('Метки должны быть непосредственно в теле выбранной функции')
    regions, opened = {}, None
    for marker, line, _ in markers.values:
        begin = re.fullmatch('# aps:region (' + IDENTITY + ') v2', marker)
        end = re.fullmatch('# aps:end (' + IDENTITY + ')', marker)
        if begin:
            if opened or begin[1] in regions: fail('Диапазоны пересекаются или повторяются')
            opened = (begin[1], line)
        elif end:
            if opened is None or end[1] != opened[0]: fail('Граница region не совпала')
            regions[opened[0]] = (opened[1], line); opened = None
        elif not re.fullmatch('# aps:node (' + IDENTITY + ')', marker): fail('Неизвестная метка проекта')
    if opened or not regions: fail('Нужен завершённый region v2')
    region = program.get('region')
    if region is None and len(regions) == 1: region = next(iter(regions))
    if region not in regions: fail('Выберите ровно один region в manifest')
    start, end = regions[region]
    statements = [node for node in fn.body.body if start < positions[node].start.line < end]
    if not statements or any(positions[node].end.line >= end for node in statements): fail('Region должен содержать отдельные команды')
    refs = {alias: alias for alias in program['inputs']}
    rebound = {name: [node for node in nodes if positions[node].start.line < end] for name, nodes in writes(fn.body).items()}
    if any(rebound.get(name) for name in (planner_name, project_name)):
        fail('Параметры planner/project переопределяются до конца region')
    # Resolve explicit project lookups, never evaluate arbitrary input builders.
    for alias, binding in program['inputs'].items():
        if alias in parameters:
            if rebound.get(alias): fail('Параметр входа переопределён до конца region')
            continue
        assignments = []
        for node in fn.body.body:
            if positions[node].start.line >= start: break
            if isinstance(node, cst.SimpleStatementLine):
                for item in node.body:
                    if isinstance(item, cst.Assign) and any(isinstance(t.target, cst.Name) and t.target.value == alias for t in item.targets): assignments.append(item)
        if len(assignments) != 1 or len(assignments[0].targets) != 1 or _get_item(assignments[0].value, project_name) != binding['entity']:
            fail('Вход ' + alias + ' должен быть параметром функции или явным project.get_item из manifest')
        if rebound.get(alias) != [assignments[0].targets[0].target]:
            fail('Вход переопределён вне управляемой привязки: ' + alias)
    steps, definitions, source_map = [], {}, {}
    node_markers = [(marker.removeprefix('# aps:node '), line) for marker, line, _ in markers.values if marker.startswith('# aps:node ') and start < line < end]
    previous_line, previous_id = start, None
    for statement in statements:
        position = positions[statement]
        candidates = [(identity, line) for identity, line in node_markers if previous_line < line < position.start.line]
        if len(candidates) != 1: fail('Перед каждой командой нужен один stable node ID')
        identity = candidates[0][0]
        if identity in definitions or identity in program['inputs']: fail('Идентификатор узла повторяется')
        if not isinstance(statement, cst.SimpleStatementLine) or len(statement.body) != 1 or not isinstance(statement.body[0], cst.Assign): fail('В region разрешены только присваивания результатов MissionPlanner')
        assignment = statement.body[0]
        if len(assignment.targets) != 1 or not isinstance(assignment.targets[0].target, cst.Name): fail('Результат должен иметь одно имя')
        variable = assignment.targets[0].target.value
        if variable in refs or variable in {planner_name, project_name}: fail('Повторное присваивание требует отдельного имени результата')
        call = assignment.value
        if not isinstance(call, cst.Call) or not isinstance(call.func, cst.Attribute) or not isinstance(call.func.value, cst.Name) or call.func.value.value != planner_name or call.func.attr.value.startswith('_'):
            fail('Нужен прямой вызов публичной операции MissionPlanner')
        positional = [arg for arg in call.args if arg.keyword is None]
        keywords = [arg for arg in call.args if arg.keyword is not None]
        if any(arg.star for arg in call.args) or len(positional) > 1 or len({arg.keyword.value for arg in keywords}) != len(keywords): fail('Нужны явные уникальные аргументы')
        objects = positional + [arg for arg in keywords if arg.keyword.value == 'obj']
        if len(objects) != 1: fail('Нужен один явный obj')
        obj = objects[0].value
        if isinstance(obj, cst.Name) and obj.value == 'None': reference = None
        elif isinstance(obj, cst.Name) and obj.value in refs: reference = '@' + refs[obj.value]
        else:
            item = _get_item(obj, project_name)
            aliases = [alias for alias, binding in program['inputs'].items() if binding['entity'] == item]
            if len(aliases) != 1: fail('Объект должен ссылаться на объявленный вход или предыдущий результат')
            reference = '@' + aliases[0]
        attrs = {}
        for arg in keywords:
            key = arg.keyword.value
            if key == 'obj': continue
            if key in {'operation', 'after', 'attributes'}: fail('Служебный аргумент не входит в грамматику обычного вызова')
            attrs[key] = _value(arg.value, refs)
        definitions[identity] = {'operation': call.func.attr.value, 'obj': reference, 'attributes': attrs,
                                 'after': [previous_id] if previous_id else []}
        refs[variable] = identity
        steps.append(Step(identity, variable, statement, call))
        source_map[identity] = {'path': path, 'start': [position.start.line, position.start.column],
            'end': [position.end.line, position.end.column], 'source_hash': source_hash(text)}
        previous_line, previous_id = position.end.line, identity
    if any(line > previous_line for _, line in node_markers): fail('Метка node не относится к команде')
    name = graph_name or program.get('graph_name') or region
    description['sections']['program']['graph_name'] = name
    description['sections']['program']['region'] = region
    try:
        profile = EngineProfile.from_dict(program['profile']) if 'profile' in program else EngineProfile(name='project-source')
        entity = PipelineDefinition(name=name, profile=profile, steps=definitions, **program.get('graph_metadata', {})).to_dict()
    except Exception:
        fail('Проекция не соответствует PipelineDefinition', '1259_SOURCE_ENTITY_INVALID')
    opaque = [{'path': path, 'start': [1, 0], 'end': [start, 0]},
              {'path': path, 'start': [end, 0], 'end': [len(lines) + 1, 0]}]
    opaque.extend({'path': item, 'start': [1, 0], 'end': [len(selected[item].splitlines()) + 1, 0]} for item in paths if item != path)
    return ProjectSource(description, selected, modules, path, fn, region, (start, end), steps, entity,
        {key: binding['entity'] for key, binding in program['inputs'].items()}, source_map, opaque)


def sequence(steps):
    """Use control edges, not JSON key order (canonical storage sorts keys)."""
    children = {}
    for identity, step in steps.items():
        after = step.get('after', [])
        if isinstance(after, str): after = [after]
        if not isinstance(after, list) or len(after) > 1:
            fail('Этот Python region требует одной последовательности after', '1287_SOURCE_ORDER_UNSUPPORTED')
        parent = after[0] if after else None
        if parent is not None and parent not in steps or parent in children:
            fail('Для Python region нужен однозначный последовательный порядок', '1287_SOURCE_ORDER_UNSUPPORTED')
        children[parent] = identity
    ordered, current = [], None
    while current in children:
        current = children[current]
        if current in ordered: fail('Цикл after не является последовательным Python', '1287_SOURCE_ORDER_UNSUPPORTED')
        ordered.append(current)
    if len(ordered) != len(steps): fail('Последовательность region неполна', '1287_SOURCE_ORDER_UNSUPPORTED')
    return ordered


def _expression(value, names):
    if isinstance(value, str) and value.startswith('@@'): return expression(value[1:])
    if isinstance(value, str) and value.startswith('@'):
        if value[1:] not in names: fail('Ссылка не имеет имени Python', '1296_SOURCE_REFERENCE_UNSUPPORTED')
        return cst.Name(names[value[1:]])
    if isinstance(value, list): return cst.List([cst.Element(_expression(item, names)) for item in value])
    if isinstance(value, dict): return cst.Dict([cst.DictElement(expression(key), _expression(item, names)) for key, item in value.items()])
    return expression(value)


def board_program(entity, bindings, *, read_input=None, input_files=None):
    """Emit editable planner calls for a board-authored sequential program."""
    from planner.program_source import project_program

    desired = PipelineDefinition.from_dict(entity).to_dict()
    ordered = sequence(desired['steps'])
    if not ordered:
        fail('Добавьте операцию в граф')
    desc = project_program(desired['name'], inputs=bindings, region='calculation')
    desc['data_files'] = ['physical_inputs.json']
    program = desc['sections']['program']
    program['profile'] = desired['profile']
    program['graph_metadata'] = {key: desired[key] for key in ('isactive', 'provenance', 'payload_refs') if key in desired}
    names = {alias: identifier(alias) for alias in bindings}
    lines = ['from pathlib import Path', 'from planner import MissionPlanner',
             'from planner.client.project_inputs import load_project_inputs',
             '', 'INPUT_VERSIONS = {}', '', 'def make_project():',
             '    return load_project_inputs(Path(__file__).with_name("physical_inputs.json"), INPUT_VERSIONS)',
             '', 'def run_experiment(planner, project):']
    for alias, name in bindings.items():
        lines.append(f'    {alias} = project.get_item({name!r})')
    lines.append('    # aps:region calculation v2')
    used = {*names, 'planner', 'project'}
    for identity in ordered:
        step = desired['steps'][identity]
        if not re.fullmatch(IDENTITY, identity):
            fail('Некорректное имя узла')
        operation = identifier(step['operation'])
        if operation.startswith('_'):
            fail('Выберите публичную операцию')
        result = identity if identity.isidentifier() and not keyword.iskeyword(identity) else 'result'
        while result in used:
            result += '_'
        used.add(result)
        args = [cst.Arg(_expression(step.get('obj'), names))]
        args.extend(cst.Arg(_expression(value, names), keyword=cst.Name(identifier(key)))
                    for key, value in arguments(step).items())
        call = cst.Call(cst.Attribute(cst.Name('planner'), cst.Name(operation)), args)
        lines.extend([f'    # aps:node {identity}', f'    {result} = ' + cst.Module([]).code_for_node(call)])
        names[identity] = result
    lines.extend(['    # aps:end calculation', '    return ' + result, '', 'def main():',
                  '    project = make_project()', '    with MissionPlanner(project) as planner:',
                  '        return run_experiment(planner, project)', '', 'if __name__ == "__main__":', '    main()', ''])
    inputs = {}
    if read_input:
        pending = list(bindings.values())
        while pending:
            name = pending.pop()
            if name in inputs:
                continue
            item = read_input(name)
            inputs[name] = item
            if item.get('format_id') == 'experiment-system-1.0':
                pending.extend(binding['input_ref'] for binding in item['data'].get('model_bindings', []))
    parsed = parse(desc, {'main.py': '\n'.join(lines),
                         'physical_inputs.json': json.dumps({'type': 'MissionProject', 'name': 'experiment', 'items': inputs},
                                                          ensure_ascii=False, allow_nan=False, separators=(',', ':'))})
    if parsed.entity != desired:
        fail('Не удалось воспроизвести операции и порядок графа', '1298_SOURCE_ROUNDTRIP')
    if inputs and any(item.get('format_id') == 'experiment-system-1.0' for item in inputs.values()):
        from aps_app.code.physical_sources import canonical_program
        source = canonical_program(parsed.document(), inputs.__getitem__, board_snapshot='physical_inputs.json', input_files=input_files)
        return parse(source['manifest'], source['files'])
    return parsed


def rebind(parsed, bindings):
    """Change the bound object for a declared input, preserving its Python variable and trivia."""
    if not isinstance(bindings, dict) or set(bindings) != set(parsed.bindings):
        fail('Состав именованных входов изменяется совместно с region', '1253_SOURCE_BINDINGS_MISMATCH')
    if any(not isinstance(name, str) or not name for name in bindings.values()):
        fail('Для каждого входа требуется имя объекта', '1252_SOURCE_BINDINGS_INVALID')
    from aps_app.code.managed import patch_literal
    from aps_app.code.embedded import replace

    desc = deepcopy(parsed.manifest)
    program = desc['sections']['program']
    project = program['project_parameter']
    replacements = {}
    def rename(call, name):
        argument, = call.args
        replacements[call] = call.with_changes(args=[argument.with_changes(value=patch_literal(argument.value, name))])

    # parse() already checked every alias's single definition before the region.
    for line in parsed.function.body.body:
        if line is parsed.steps[0].statement:
            break
        if isinstance(line, cst.SimpleStatementLine):
            for stmt in line.body:
                if isinstance(stmt, cst.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0].target, cst.Name):
                    alias = stmt.targets[0].target.value
                    if alias in bindings and bindings[alias] != parsed.bindings[alias] and _get_item(stmt.value, project) == parsed.bindings[alias]:
                        rename(stmt.value, bindings[alias])
    for step in parsed.steps:
        for argument in step.call.args:
            if argument.keyword is None or argument.keyword.value == 'obj':
                old = _get_item(argument.value, project)
                if old is not None:
                    alias, = [key for key, name in parsed.bindings.items() if old == name]
                    if bindings[alias] != old:
                        rename(argument.value, bindings[alias])
    for alias, name in bindings.items():
        program['inputs'][alias]['entity'] = name
    target = desc['sections'].get('goals', {}).get('target')
    if target:
        destinations = {bindings[alias] for alias, old in parsed.bindings.items() if old == target['entity']}
        if len(destinations) == 1:
            target['entity'], = destinations

    class Rename(cst.CSTTransformer):
        def leave_Call(self, original, updated):
            return replacements.get(original, updated)

    files = dict(parsed.files)
    files[parsed.path] = parsed.modules[parsed.path].visit(Rename()).code
    entry = symbol(desc['entrypoint'])[0]
    files[entry] = replace(files[entry], desc)
    return parse(desc, files)


def patch(value, files, entity, *, bindings=None):
    parsed = parse(value, files)
    if bindings is not None and parsed.bindings != bindings:
        parsed = rebind(parsed, bindings)
    try: desired = PipelineDefinition.from_dict(entity).to_dict()
    except Exception: fail('Нужна корректная PipelineDefinition', '1259_SOURCE_ENTITY_INVALID')
    if digest(desired) == digest(parsed.entity): return parsed
    ordered = sequence(desired['steps'])
    if not ordered: fail('Нельзя удалить весь управляемый участок')
    if any(not re.fullmatch(IDENTITY, identity) for identity in ordered): fail('Некорректный stable node ID')
    if set(ordered) & parsed.bindings.keys(): fail('ID шага совпал с входом')
    previous = {step.identity: step for step in parsed.steps}
    removed = [step for step in parsed.steps if step.identity not in desired['steps']]
    class Names(cst.CSTVisitor):
        def __init__(self): self.values = []
        def visit_Name(self, node): self.values.append(node.value)
    free_names = Names()
    for node in parsed.function.body.body:
        if all(node is not step.statement for step in parsed.steps): node.visit(free_names)
    if any(step.variable in free_names.values for step in removed):
        fail('Удаляемый результат используется свободным кодом; сначала измените эту ссылку в IDE', '1286_SOURCE_OPAQUE_REFERENCE')
    all_names = Names(); parsed.function.visit(all_names)
    used = set(all_names.values)
    variables = {identity: step.variable for identity, step in previous.items() if identity in desired['steps']}
    for identity in ordered:
        if identity not in variables:
            candidate = 'aps_' + re.sub('[^A-Za-z0-9_]', '_', identity)
            name, suffix = candidate, 1
            while name in used: suffix += 1; name = candidate + '_' + str(suffix)
            variables[identity] = name; used.add(name)
    names = {alias: alias for alias in parsed.bindings}
    first = parsed.steps[0].statement
    leading = list(first.leading_lines)
    marker = '# aps:region ' + parsed.region + ' v2'
    mark = next((i for i, line in enumerate(leading) if line.comment and line.comment.value == marker), None)
    if mark is None: fail('Граница region не принадлежит первому выражению')
    prefix = leading[:mark + 1]
    missing = []
    for step in removed:
        missing.extend(comment for comment in comments(step.statement)
                       if not comment.startswith(('# aps:node ', '# aps:region ', '# aps:end ')))
    replacement = []
    for index, identity in enumerate(ordered):
        definition = desired['steps'][identity]
        operation = identifier(definition['operation'])
        if operation.startswith('_'): fail('Нужна публичная операция')
        params = arguments(definition)
        if any(not isinstance(key, str) or not key.isidentifier() or keyword.iskeyword(key)
               or key in {'obj', 'operation', 'attributes', 'after'} for key in params): fail('Параметр нельзя представить именованным аргументом Python')
        obj = _expression(definition.get('obj'), names)
        old = previous.get(identity)
        if old:
            # JSON objects can arrive sorted. Keyword order and trivia belong to the author's file.
            prior = parsed.entity['steps'][identity]
            previous_params = arguments(prior)
            args = []
            for argument in old.call.args:
                key = argument.keyword.value if argument.keyword else 'obj'
                if key == 'obj':
                    args.append(argument if prior['obj'] == definition.get('obj') else argument.with_changes(value=obj))
                elif key in params:
                    if digest(previous_params[key]) != digest(params[key]):
                        argument = argument.with_changes(value=_expression(params[key], names))
                    args.append(argument)
            for key in params:
                if key not in previous_params:
                    args.append(cst.Arg(value=_expression(params[key], names), keyword=cst.Name(key)))
            call = old.call.with_changes(func=old.call.func.with_changes(attr=cst.Name(operation)), args=args)
            statement = old.statement.with_changes(body=[old.statement.body[0].with_changes(value=call)])
            if old.statement is first: statement = statement.with_changes(leading_lines=leading[mark + 1:])
            lost = Counter(comments(old.call)) - Counter(comments(call))
            orphaned = [cst.EmptyLine(comment=cst.Comment(comment)) for comment, count in lost.items() for _ in range(count)]
            statement = statement.with_changes(leading_lines=(*statement.leading_lines, *orphaned))
        else:
            call = cst.Call(cst.Attribute(cst.Name(parsed.manifest['sections']['program']['planner_parameter']), cst.Name(operation)),
                [cst.Arg(obj), *[cst.Arg(_expression(item, names), keyword=cst.Name(key)) for key, item in params.items()]])
            statement = cst.SimpleStatementLine([cst.Assign([cst.AssignTarget(cst.Name(variables[identity]))], call)],
                leading_lines=[cst.EmptyLine(comment=cst.Comment('# aps:node ' + identity))])
        if index == 0:
            orphaned = [cst.EmptyLine(comment=cst.Comment(comment)) for comment in missing]
            statement = statement.with_changes(leading_lines=(*prefix, *orphaned, *statement.leading_lines))
        replacement.append(statement)
        names[identity] = variables[identity]
    original = list(parsed.function.body.body)
    start = next(i for i, node in enumerate(original) if node is parsed.steps[0].statement)
    stop = next(i for i, node in enumerate(original) if node is parsed.steps[-1].statement)
    class Replace(cst.CSTTransformer):
        def leave_FunctionDef(self, old, updated):
            return updated.with_changes(body=updated.body.with_changes(body=(*original[:start], *replacement, *original[stop + 1:]))) if old is parsed.function else updated
    changed_files = {**parsed.files, parsed.path: parsed.modules[parsed.path].visit(Replace()).code}
    changed_manifest = deepcopy(parsed.manifest)
    program = changed_manifest['sections']['program']
    program['graph_name'] = desired['name']
    if desired['profile'] != parsed.entity['profile']:
        program['profile'] = desired['profile']
    for key in ('isactive', 'provenance', 'payload_refs'):
        if desired.get(key) != parsed.entity.get(key):
            program.setdefault('graph_metadata', {})[key] = desired[key]
    from aps_app.code.embedded import replace
    entry=symbol(changed_manifest['entrypoint'])[0]
    changed_files[entry]=replace(changed_files[entry],changed_manifest)
    result = parse(changed_manifest, changed_files)
    for step in desired['steps'].values():
        if isinstance(step.get('after'), str): step['after'] = [step['after']]
    if result.entity != desired: fail('Правка изменила смысл проекции', '1298_SOURCE_ROUNDTRIP')
    return result
