"""Static projection of explicitly owned MissionPlanner calls in a Python project.

No import, eval, compilation or function invocation occurs here. Snapshot and
collection builders remain user code; the selected region has one linear control
flow and lowers to the existing MSB PipelineDefinition.
"""

import keyword
import re
from copy import deepcopy
from dataclasses import dataclass

import libcst as cst
from libcst.metadata import MetadataWrapper, PositionProvider

from aps_app.projects.code import population
from aps_app.projects.code.embedded import _get_item, experiment_description, module, project_header, replace
from aps_app.projects.code.managed import comments, expression, literal, orphaned_comments, patch_literal, source_hash
from aps_app.projects.code.project_manifest import (
    FORMAT as FORMAT, IDENTITY, declared_paths, fail, identifier,
    manifest, source_paths as source_paths, symbol,
)
from aps_app.workspaces.source.git import text_file
from planner.domain import EngineProfile, PipelineDefinition
from planner.workflow import arguments
from planner.domain.content import digest

SOURCE_FORMAT = 'aps-project-source-2.0'


def function(mod, name):
    matches = [node for node in mod.body if isinstance(node, cst.FunctionDef) and node.name.value == name]
    if len(matches) != 1: fail('Нужна одна объявленная функция: ' + name)
    return matches[0]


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
    lookups: dict[cst.Call, str]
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


def _step_name(identity, used):
    if (identity.isidentifier() and not keyword.iskeyword(identity)
            and identity not in used and not identity.startswith('_step_')):
        return identity
    return '_step_' + identity.encode().hex()


def _step_id(variable):
    if variable.startswith('_step_'):
        try:
            name = bytes.fromhex(variable[6:]).decode()
            if re.fullmatch(IDENTITY, name):
                return name
        except ValueError:
            pass
    return variable


def _return_line(fn):
    line = fn.body.body[-1]
    if isinstance(line, cst.SimpleStatementLine) and len(line.body) == 1 and isinstance(line.body[0], cst.Return):
        return line


def _outputs(fn, refs):
    line = _return_line(fn)
    node = line.body[0].value if line else None
    if node is None or isinstance(node, cst.Name) and node.value == 'None':
        return None

    def reference(value):
        if not isinstance(value, cst.Name) or value.value not in refs:
            fail('В return укажите имя входа, результата шага или кортеж таких имён')
        return refs[value.value]

    if isinstance(node, cst.Tuple):
        return [reference(item.value if isinstance(item, cst.Element) else item) for item in node.elements]
    return reference(node)


def _return_text(selection, names):
    def name(key):
        if not isinstance(key, str) or key not in names:
            fail('Результат программы должен ссылаться на вход или шаг', '1253_SOURCE_BINDINGS_MISMATCH')
        return names[key]

    if selection is None:
        return 'None'
    if isinstance(selection, list):
        if not selection:
            return '()'
        return ', '.join(map(name, selection)) + (',' if len(selection) == 1 else '')
    return name(selection)


def _calculation(fn, program, positions, lines):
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
    regions, node_markers, opened = {}, {}, None
    for marker, line, _ in markers.values:
        begin = re.fullmatch('# aps:region (' + IDENTITY + ') v2', marker)
        end = re.fullmatch('# aps:end (' + IDENTITY + ')', marker)
        if begin:
            if opened or begin[1] in regions: fail('Диапазоны пересекаются или повторяются')
            opened = (begin[1], line)
        elif end:
            if opened is None or end[1] != opened[0]: fail('Граница region не совпала')
            regions[opened[0]] = (opened[1], line); opened = None
        elif match := re.fullmatch('# aps:node (' + IDENTITY + ')', marker):
            node_markers[line] = match[1]
        else:
            fail('Неизвестная метка проекта')
    if not markers.values:
        # The function body is the program. Refuse dynamic control flow instead
        # of silently dropping a call that a local Python execution would make.
        statements = list(fn.body.body)
        def single(line):
            return line.body[0] if isinstance(line, cst.SimpleStatementLine) and len(line.body) == 1 else None
        first = single(statements[0])
        if isinstance(first, cst.Expr) and isinstance(first.value, cst.SimpleString):
            statements.pop(0)
        if statements and isinstance(single(statements[-1]), cst.Return):
            statements.pop()
        while statements:
            item = single(statements[0])
            if not isinstance(item, cst.Assign) or _get_item(item.value, program['project_parameter']) is None:
                break
            statements.pop(0)
        if not statements:
            fail('Добавьте вызов planner в run_experiment')
        return ('calculation', positions[statements[0]].start.line - 1,
                positions[statements[-1]].end.line + 1, statements, None)
    if opened or not regions: fail('Нужен завершённый region v2')
    region = program.get('region')
    if region is None and len(regions) == 1: region = next(iter(regions))
    if region not in regions: fail('Выберите ровно один region в manifest')
    start, end = regions[region]
    statements = [node for node in fn.body.body if start < positions[node].start.line < end]
    if not statements or any(positions[node].end.line >= end for node in statements): fail('Region должен содержать отдельные команды')
    return region, start, end, statements, node_markers


def read_project(paths, content, *, graph_name=None):
    """Project just the declared files, retaining the tree used for the declaration."""
    from functools import cache
    content = cache(content)
    main, desc = project_header(paths, content)
    if desc:
        files = {path: content(path) for path in declared_paths(desc)}
        return parse(desc, files, graph_name=graph_name, main=main)


def parse(value, files, *, graph_name=None, main=None):
    description = manifest(value) if main is None else value
    paths = declared_paths(description)
    if not isinstance(files, dict) or any(path not in files for path in paths): fail('Не хватает объявленных файлов проекта')
    selected = {path: text_file(files[path]) for path in paths}
    if sum(len(text.encode()) for text in selected.values()) > 4 * 1024**2: fail('Объявленные исходники превышают 4 MiB', '1277_SOURCE_LIMIT')
    world_paths = {name+'.py' for name in description.get('physical_worlds', {}).values()}
    modules = {path: main if path == 'main.py' and main is not None else module(text)
               for path, text in selected.items() if path.endswith('.py') and path not in world_paths}
    for row in [*description['sections'].values(), {'symbol': description['entrypoint']}]:
        path, name = symbol(row['symbol']); function(modules[path], name)
    program = description['sections']['program']; path, name = symbol(program['symbol'])
    mod, text = modules[path], selected[path]
    fn = function(mod, name)
    named = (len(fn.decorators) == 1 and isinstance(fn.decorators[0].decorator, cst.Call)
             and cst.helpers.get_full_name_for_node(fn.decorators[0].decorator.func) == 'experiment')
    if (fn.decorators and not named) or fn.asynchronous or not isinstance(fn.body, cst.IndentedBlock):
        fail('Управляемая программа — обычная функция с отступом без decorators/async')
    parameters = {p.name.value for p in (*fn.params.posonly_params, *fn.params.params, *fn.params.kwonly_params)}
    planner_name, project_name = program['planner_parameter'], program['project_parameter']
    if not {planner_name, project_name} <= parameters: fail('Не совпали параметры функции planner/project')
    positions = MetadataWrapper(mod, unsafe_skip_copy=True).resolve(PositionProvider)
    lines = text.splitlines()
    region, start, end, statements, node_markers = _calculation(fn, program, positions, lines)
    refs = {alias: alias for alias in program['inputs']}
    rebound = {name: [node for node in nodes if positions[node].start.line < end] for name, nodes in writes(fn.body).items()}
    if node_markers is None and (parameters != {planner_name, project_name} or name != 'run_experiment'):
        fail('Объявите run_experiment(planner, project)')
    if any(rebound.get(name) for name in (planner_name, project_name)):
        fail('Параметры planner/project переопределяются до конца region')
    # Keep only verified calls so a later edit never touches independent Python.
    lookups = {}
    for alias, binding in program['inputs'].items():
        if alias in parameters:
            if rebound.get(alias): fail('Параметр входа переопределён до конца region')
            continue
        assignments = []
        for node in fn.body.body:
            if positions[node].start.line > start: break
            if isinstance(node, cst.SimpleStatementLine):
                for item in node.body:
                    if isinstance(item, cst.Assign) and any(isinstance(t.target, cst.Name) and t.target.value == alias for t in item.targets): assignments.append(item)
        if len(assignments) != 1 or len(assignments[0].targets) != 1 or _get_item(assignments[0].value, project_name) != binding['entity']:
            fail('Вход ' + alias + ' должен быть параметром функции или явным project.get_item из manifest')
        if rebound.get(alias) != [assignments[0].targets[0].target]:
            fail('Вход переопределён вне управляемой привязки: ' + alias)
        lookups[assignments[0].value] = alias
    steps, definitions, source_map = [], {}, {}
    file_hash = source_hash(text)
    previous_line, previous_id = start, None
    for statement in statements:
        position = positions[statement]
        if not isinstance(statement, cst.SimpleStatementLine) or len(statement.body) != 1 or not isinstance(statement.body[0], cst.Assign): fail('В region разрешены только присваивания результатов MissionPlanner')
        assignment = statement.body[0]
        if len(assignment.targets) != 1 or not isinstance(assignment.targets[0].target, cst.Name): fail('Результат должен иметь одно имя')
        variable = assignment.targets[0].target.value
        if node_markers is None:
            identity = _step_id(variable)
        else:
            candidates = [node_markers[line] for line in range(previous_line + 1, position.start.line) if line in node_markers]
            if len(candidates) != 1: fail('Перед каждой командой нужен один stable node ID')
            identity = candidates[0]
        if identity in definitions or identity in program['inputs']: fail('Идентификатор узла повторяется')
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
            lookups[obj] = aliases[0]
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
            'end': [position.end.line, position.end.column], 'source_hash': file_hash}
        previous_line, previous_id = position.end.line, identity
    if node_markers and any(previous_line < line < end for line in node_markers): fail('Метка node не относится к команде')
    name = graph_name or program.get('graph_name') or region
    description['sections']['program']['graph_name'] = name
    description['sections']['program']['region'] = region
    try:
        profile = EngineProfile.from_dict(program['profile']) if 'profile' in program else EngineProfile(name='project-source')
        entity = PipelineDefinition(name=name, profile=profile, steps=definitions, **program.get('graph_metadata', {})).to_dict()
    except Exception:
        fail('Проекция не соответствует PipelineDefinition', '1259_SOURCE_ENTITY_INVALID')
    if node_markers is None:
        entity['provenance']['python_return'] = _outputs(fn, refs)
    population.project(modules.get('variants.py', mod), entity)
    opaque = [{'path': path, 'start': [1, 0], 'end': [start, 0]},
              {'path': path, 'start': [end, 0], 'end': [len(lines) + 1, 0]}]
    opaque.extend({'path': item, 'start': [1, 0], 'end': [len(selected[item].splitlines()) + 1, 0]} for item in paths if item != path)
    return ProjectSource(description, selected, modules, path, fn, region, (start, end) if node_markers else (start + 1, end - 1), steps, entity,
        {key: binding['entity'] for key, binding in program['inputs'].items()}, lookups, source_map, opaque)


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


def _expression(value, names, original=None):
    """Retain the author's layout and comments, including references in containers."""
    if isinstance(original, cst.Dict) and isinstance(value, dict):
        if {literal(item.key) for item in original.elements} == value.keys():
            return original.with_changes(elements=[
                item.with_changes(value=_expression(value[literal(item.key)], names, item.value))
                for item in original.elements])
    if isinstance(original, cst.List) and isinstance(value, list) and len(value) == len(original.elements):
        return original.with_changes(elements=[
            item.with_changes(value=_expression(next_value, names, item.value))
            for item, next_value in zip(original.elements, value)])
    if original is not None and not isinstance(original, (cst.Dict, cst.List, cst.Name)):
        if not (isinstance(value, (dict, list)) or isinstance(value, str) and value.startswith('@')):
            return patch_literal(original, value)
    if isinstance(value, str) and value.startswith('@@'): return expression(value[1:])
    if isinstance(value, str) and value.startswith('@'):
        if value[1:] not in names: fail('Ссылка не имеет имени Python', '1296_SOURCE_REFERENCE_UNSUPPORTED')
        return cst.Name(names[value[1:]])
    if isinstance(value, list): return cst.List([cst.Element(_expression(item, names)) for item in value])
    if isinstance(value, dict): return cst.Dict([cst.DictElement(expression(key), _expression(item, names)) for key, item in value.items()])
    return expression(value)


def _canonical_graph(entity):
    """Compare MSB's equivalent flat/nested parameters in the parser's representation."""
    graph = PipelineDefinition.from_dict(entity).to_dict()
    for key, step in graph['steps'].items():
        after = step.get('after', [])
        graph['steps'][key] = {
            'operation': step['operation'], 'attributes': arguments(step),
            'after': [after] if isinstance(after, str) else after,
            **({'obj': step['obj']} if 'obj' in step else {}),
        }
    return graph


def generate_calculation(entity, bindings):
    """Emit editable planner calls for a board-authored sequential program."""
    desired = _canonical_graph(entity)
    ordered = sequence(desired['steps'])
    if not ordered:
        fail('Добавьте операцию в граф')
    desc = experiment_description(bindings, desired['name'])
    program = desc['sections']['program']
    profile = desired['profile']
    if profile != EngineProfile(name='project-source').to_dict():
        defaults = EngineProfile(name=profile['name']).to_dict()
        program['profile'] = {key: value for key, value in profile.items()
                              if key in {'type', 'name'} or defaults.get(key) != value}
    defaults = {'isactive': True, 'payload_refs': {}}
    metadata = {k: desired[k] for k, default in defaults.items() if k in desired and desired[k] != default}
    if provenance := population.metadata(desired):
        metadata['provenance'] = provenance
    if metadata:
        program['graph_metadata'] = metadata
    names = {alias: identifier(alias) for alias in bindings}
    lines = ['def run_experiment(planner, project):']
    for alias, name in bindings.items():
        lines.append(f'    {alias} = project.get_item({name!r})')
    used = {*names, 'planner', 'project'}
    for identity in ordered:
        step = desired['steps'][identity]
        if not re.fullmatch(IDENTITY, identity):
            fail('Некорректное имя узла')
        operation = identifier(step['operation'])
        if operation.startswith('_'):
            fail('Выберите публичную операцию')
        result = _step_name(identity, used)
        used.add(result)
        render = cst.Module([]).code_for_node
        args = [render(_expression(step.get('obj'), names))]
        for key, value in arguments(step).items():
            text = render(_expression(value, names))
            if len(text) > 85 and isinstance(value, (dict, list)) and '@' not in text:
                from pprint import pformat
                text = pformat(value, sort_dicts=False, width=80).replace('\n', '\n' + ' ' * (9 + len(key)))
            args.append(f'{identifier(key)}={text}')
        prefix = f'    {result} = planner.{operation}('
        line = prefix + ', '.join(args) + ')'
        if len(line) > 110:
            line = prefix + '\n        ' + ',\n        '.join(args) + ',\n    )'
        lines.append(line)
        names[identity] = result
    # Only a new board without an explicit return needs an initial selection.
    provenance = desired['provenance']
    if 'python_return' not in provenance:
        selection = ordered[-1]
        for index, (before, after) in enumerate(zip(ordered, ordered[1:])):
            step = desired['steps'][after]
            if (desired['steps'][before]['operation'] == 'check' and step['operation'] == 'simulate'
                    and step['obj'] == '@' + before):
                selection = ordered[index:]
                break
        provenance['python_return'] = selection
    lines.append('    return ' + _return_text(provenance['python_return'], names))
    return desired, desc, '\n'.join(lines)


def rebind(parsed, bindings):
    """Change the bound object for a declared input, preserving its Python variable and trivia."""
    desc, files = deepcopy(parsed.manifest), dict(parsed.files)
    bind_inputs(parsed, bindings, desc, files)
    return finish(desc, files)


def bind_inputs(parsed, bindings, desc, files):
    if bindings == parsed.bindings:
        return
    if not isinstance(bindings, dict) or set(bindings) != set(parsed.bindings):
        fail('Состав именованных входов изменяется совместно с region', '1253_SOURCE_BINDINGS_MISMATCH')
    if any(not isinstance(name, str) or not name for name in bindings.values()):
        fail('Для каждого входа требуется имя объекта', '1252_SOURCE_BINDINGS_INVALID')
    rewrite_inputs(parsed, bindings, desc, files)
    target = desc['sections'].get('goals', {}).get('target')
    if target:
        destinations = {bindings[alias] for alias, old in parsed.bindings.items() if old == target['entity']}
        if len(destinations) == 1:
            target['entity'], = destinations


def finish(desc, files):
    entry = symbol(desc['entrypoint'])[0]
    files[entry] = replace(files[entry], desc)
    return parse(desc, files)


def rewrite_inputs(parsed, bindings, desc, files):
    """Update the caller's working copies from the input calls identified by parse()."""

    class Rename(cst.CSTTransformer):
        def leave_Call(self, original, updated):
            alias = parsed.lookups.get(original)
            if alias is None or bindings[alias] == parsed.bindings[alias]:
                return updated
            argument, = updated.args
            value = patch_literal(argument.value, bindings[alias])
            return updated.with_changes(args=[argument.with_changes(value=value)])

    program = desc['sections']['program']
    for alias, name in bindings.items():
        program['inputs'][alias]['entity'] = name
    files[parsed.path] = parsed.modules[parsed.path].visit(Rename()).code


def patch(value, files, entity, *, bindings=None):
    return patch_parsed(parse(value, files), entity, bindings=bindings)


def patch_parsed(parsed, entity, *, bindings=None):
    if bindings is not None and parsed.bindings != bindings:
        parsed = rebind(parsed, bindings)
    try: desired = _canonical_graph(entity)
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
    old = parsed.entity['provenance']
    edit_return = 'python_return' in old and desired['provenance'].setdefault('python_return', old['python_return']) != old['python_return']
    line = _return_line(parsed.function) if edit_return else None
    free_names = Names()
    for node in parsed.function.body.body:
        if node is not line and all(node is not step.statement for step in parsed.steps): node.visit(free_names)
    if any(step.variable in free_names.values for step in removed):
        fail('Удаляемый результат используется свободным кодом; сначала измените эту ссылку в IDE', '1286_SOURCE_OPAQUE_REFERENCE')
    all_names = Names(); parsed.function.visit(all_names)
    used = set(all_names.values)
    variables = {identity: step.variable for identity, step in previous.items() if identity in desired['steps']}
    marked = any(c.startswith('# aps:region ') for c in comments(parsed.steps[0].statement))
    for identity in ordered:
        if identity not in variables and not marked:
            name = _step_name(identity, used)
            if name in used:
                fail('У шага и переменной одинаковое имя')
            variables[identity] = name
            used.add(name)
        elif identity not in variables:
            candidate = 'aps_' + re.sub('[^A-Za-z0-9_]', '_', identity)
            name, suffix = candidate, 1
            while name in used: suffix += 1; name = candidate + '_' + str(suffix)
            variables[identity] = name; used.add(name)
    names = {alias: alias for alias in parsed.bindings}
    first = parsed.steps[0].statement
    leading = list(first.leading_lines)
    marker = '# aps:region ' + parsed.region + ' v2'
    mark = next((i for i, line in enumerate(leading) if line.comment and line.comment.value == marker), None)
    if mark is None:
        mark = -1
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
                        argument = argument.with_changes(value=_expression(params[key], names, argument.value))
                    args.append(argument)
            for key in params:
                if key not in previous_params:
                    args.append(cst.Arg(value=_expression(params[key], names), keyword=cst.Name(key)))
            call = old.call.with_changes(func=old.call.func.with_changes(attr=cst.Name(operation)), args=args)
            statement = old.statement.with_changes(body=[old.statement.body[0].with_changes(value=call)])
            if old.statement is first: statement = statement.with_changes(leading_lines=leading[mark + 1:])
            orphaned = orphaned_comments(old.call, call)
            statement = statement.with_changes(leading_lines=(*statement.leading_lines, *orphaned))
        else:
            call = cst.Call(cst.Attribute(cst.Name(parsed.manifest['sections']['program']['planner_parameter']), cst.Name(operation)),
                [cst.Arg(obj), *[cst.Arg(_expression(item, names), keyword=cst.Name(key)) for key, item in params.items()]])
            statement = cst.SimpleStatementLine([cst.Assign([cst.AssignTarget(cst.Name(variables[identity]))], call)],
                leading_lines=[cst.EmptyLine(comment=cst.Comment('# aps:node ' + identity))] if marked else [])
        if index == 0:
            orphaned = [cst.EmptyLine(comment=cst.Comment(comment)) for comment in missing]
            statement = statement.with_changes(leading_lines=(*prefix, *orphaned, *statement.leading_lines))
        replacement.append(statement)
        names[identity] = variables[identity]
    original = list(parsed.function.body.body)
    start = next(i for i, node in enumerate(original) if node is parsed.steps[0].statement)
    stop = next(i for i, node in enumerate(original) if node is parsed.steps[-1].statement)
    if edit_return:
        text = _return_text(desired['provenance']['python_return'], names)
        output = cst.parse_statement('return ' + text)
        if line is None:
            original.append(output)
        else:
            keep = orphaned_comments(line.body[0], output)
            original[-1] = line.with_changes(leading_lines=(*line.leading_lines, *keep), body=output.body)
    class Replace(cst.CSTTransformer):
        def leave_FunctionDef(self, old, updated):
            return updated.with_changes(body=updated.body.with_changes(body=(*original[:start], *replacement, *original[stop + 1:]))) if old is parsed.function else updated
    changed_files = {**parsed.files, parsed.path: parsed.modules[parsed.path].visit(Replace()).code}
    changed_manifest = deepcopy(parsed.manifest)
    if changed_manifest.get('physical_worlds') and population.KEY in desired.get('provenance', {}):
        if 'variants.py' not in changed_files:
            changed_manifest.setdefault('dependencies', []).append('variants.py')
        changed_files['variants.py'] = population.revise(changed_files.get('variants.py', ''), parsed.entity, desired)
    else:
        path = 'variants.py' if 'variants.py' in changed_files else parsed.path
        changed_files[path] = population.revise(changed_files[path], parsed.entity, desired)
    program = changed_manifest['sections']['program']
    program['graph_name'] = desired['name']
    if desired['profile'] != parsed.entity['profile']:
        program['profile'] = desired['profile']
    for key in ('isactive', 'provenance', 'payload_refs'):
        if key == 'provenance':
            if population.metadata(desired) != population.metadata(parsed.entity):
                program.setdefault('graph_metadata', {})[key] = population.metadata(desired)
        elif desired.get(key) != parsed.entity.get(key):
            program.setdefault('graph_metadata', {})[key] = desired[key]
    result = finish(changed_manifest, changed_files)
    if result.entity != desired: fail('Правка изменила смысл проекции', '1298_SOURCE_ROUNDTRIP')
    return result
