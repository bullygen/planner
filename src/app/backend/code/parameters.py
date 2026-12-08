"""Explicit literal parameters and their declared snapshot fields, never Python execution."""

from copy import deepcopy
from collections import Counter
import json
import re

import libcst as cst
from libcst.metadata import MetadataWrapper, PositionProvider

from aps_app.code.managed import comments, literal, patch_literal, source_hash
from planner.errors import PlannerError
from planner.storage.local_project_store import digest


def fail(message, **details):
    raise PlannerError('SOURCE_PARAMETER_INVALID', message, **details)


def _valid_part(part):
    if isinstance(part, dict):
        return len(part) == 1 and all(isinstance(k, str) and k and isinstance(v, str) and v for k, v in part.items())
    return type(part) is str or type(part) is int and part >= 0


def resolve_target(entity, path):
    """Resolve a named record in this exact snapshot, for both reading and access control."""
    value, resolved = entity, []
    try:
        for step in path:
            if isinstance(step, dict) and isinstance(value, list):
                key, expected = next(iter(step.items()))
                matches = [i for i, row in enumerate(value) if isinstance(row, dict) and row.get(key) == expected]
                if len(matches) != 1:
                    raise KeyError(key)
                step = matches[0]
            if not (isinstance(value, list) and type(step) is int or isinstance(value, dict) and isinstance(step, str)):
                raise KeyError(step)
            value = value[step]
            resolved.append(step)
    except (KeyError, IndexError, TypeError):
        raise PlannerError('SOURCE_PARAMETER_TARGET', 'Поле отсутствует или соответствует нескольким записям') from None
    return resolved, value


def validate(value, *, owners=None):
    from aps_app.code.project_source import IDENTITY, symbol
    if not isinstance(value, dict) or len(value) > 64:
        fail('parameters — словарь не более 64 объявленных параметров')
    targets = []
    for identity, row in value.items():
        if not isinstance(identity, str) or not re.fullmatch(IDENTITY, identity) or not isinstance(row, dict) or set(row) - {'symbol', 'title', 'unit', 'targets', 'overrides'}:
            fail('Нужны стабильный ID и объявление параметра')
        symbol(row.get('symbol'))
        if any(key in row and (not isinstance(row[key], str) or len(row[key]) > 200) for key in ('title', 'unit')):
            fail('Заголовок и единица — короткие строки')
        if not isinstance(row.get('targets', []), list):
            fail('targets должен быть списком')
        selected = row.get('targets', [])
        if 'overrides' in row:
            spec = row['overrides']
            if (selected or not isinstance(spec, dict) or set(spec) != {'binding', 'path', 'id_field'}
                    or not isinstance(spec['id_field'], str) or not spec['id_field']):
                fail('Переопределение коллекции задаёт binding/path/id_field отдельно от targets')
            selected = [{'binding': spec['binding'], 'path': spec['path']}]
        for target in selected:
            if (not isinstance(target, dict) or set(target) != {'binding', 'path'} or not isinstance(target['binding'], str)
                    or not target['binding'] or not isinstance(target['path'], list) or not 1 <= len(target['path']) <= 64
                    or any(not _valid_part(item) for item in target['path'])):
                fail('Нужны логический binding и путь поля')
            path = (target['binding'], *target['path'])
            scopes = owners[identity] if owners is not None else {None}
            if any(scopes & old_scopes and (path[:len(old)] == old or old[:len(path)] == path) for old_scopes, old in targets):
                fail('Параметры не могут владеть пересекающимися полями снимка')
            targets.append((scopes, path))
    return deepcopy(value)


def parse(description, files, *, selected=None):
    from aps_app.code.project_source import manifest, module, function, symbol, writes
    description = manifest(description)
    modules, result = {}, {}
    for identity, spec in description.get('parameters', {}).items():
        if selected is not None and identity not in selected:
            continue
        path, name = symbol(spec['symbol'])
        if path not in files:
            fail('Файл параметра не включён в закреплённый код', path=path)
        if path not in modules:
            mod = module(files[path]); wrapper = MetadataWrapper(mod, unsafe_skip_copy=True)
            modules[path] = (mod, wrapper.resolve(PositionProvider))
        mod, positions = modules[path]; fn = function(mod, name)
        if not isinstance(fn.body, cst.IndentedBlock):
            fail('Параметры объявляются отдельными строками в теле функции')
        marked = [statement for statement in fn.body.body if any(line.comment and line.comment.value.strip() == '# aps:parameter ' + identity
            for line in getattr(statement, 'leading_lines', []))]
        if len(marked) != 1 or not isinstance(marked[0], cst.SimpleStatementLine) or len(marked[0].body) != 1:
            fail('ID параметра должен помечать одно простое присваивание', parameter=identity)
        assignment = marked[0].body[0]
        if (not isinstance(assignment, cst.Assign) or len(assignment.targets) != 1
                or not isinstance(assignment.targets[0].target, cst.Name)):
            fail('Параметр задаётся как name = JSON-литерал', parameter=identity)
        variable = assignment.targets[0].target.value
        if len(writes(fn.body).get(variable, [])) != 1:
            fail('Повторное присваивание параметру неоднозначно', parameter=identity)
        value = literal(assignment.value); span = positions[assignment.value]
        result[identity] = {**spec, 'value': value, 'variable': variable,
            'source_map': {'path': path, 'start': [span.start.line, span.start.column], 'end': [span.end.line, span.end.column],
                           'source_hash': source_hash(files[path])}, '_node': assignment, '_module': mod}
    return description, result


def public(entries):
    return {identity: {key: value for key, value in row.items() if not key.startswith('_')} for identity, row in entries.items()}


def verify_snapshot(entries, entities, bindings, *, collections=None):
    by_name = {row['name']: row for row in entities}
    def target_value(target, identity):
        name = bindings.get(target['binding'])
        return resolve_target(by_name.get(name), target['path'])[1]
    for identity, spec in entries.items():
        for target in spec.get('targets', []):
            value = target_value(target, identity)
            if digest(value) != digest(spec['value']):
                raise PlannerError('SOURCE_PARAMETER_MISMATCH', 'Значение снимка не совпадает с литералом кода', parameter=identity)
        if 'overrides' in spec:
            from planner.domain.collection_overrides import apply_record_overrides
            if collections is None or identity not in collections:
                raise PlannerError('SOURCE_COLLECTION_BASE_REQUIRED', 'Нужна исходная коллекция генератора', parameter=identity)
            expected = apply_record_overrides(collections[identity], spec['value'], id_field=spec['overrides']['id_field'])
            if digest(target_value(spec['overrides'], identity)) != digest(expected):
                raise PlannerError('SOURCE_COLLECTION_MISMATCH', 'Выход генератора не соответствует переопределениям', parameter=identity)


def verify_bound_inputs(service, project, revision, snapshot, description, files, bindings, *, connection):
    """A parameterized program cannot silently run against older field values."""
    from aps_app.code.input_versions import verify as verify_versions
    verify_versions(description, files, snapshot)
    if 'generators' in description:
        from aps_app.code.generators import verify
        verify(service, project, revision, snapshot, description, files, bindings, connection=connection)
        return
    from aps_app.code.preparation_source import verify_bound_sources
    if not description.get('parameters') or not bindings:
        verify_bound_sources(service, project, revision, description, files, bindings)
        return
    from planner.domain import ArtifactRef
    _, entries = parse(description, files)
    references = json.loads(revision['prepared_refs']); matched = False
    for name in set(bindings.values()):
        if name not in references:
            continue
        origin = json.loads(service.store.read_artifact(project, ArtifactRef.from_dict(references[name])))
        declared = {key: {field: value for field, value in spec.items() if field in {'symbol', 'title', 'unit', 'targets', 'overrides'}}
                    for key, spec in origin.get('parameters', {}).items()}
        if declared != description['parameters']:
            continue
        matched = True
        from aps_app.code.collection_overrides import load_bases
        verify_snapshot(entries, list(snapshot.to_dict()['items'].values()), origin['bindings'], collections=load_bases(service.store, project, origin))
        if any(digest(row['value']) != digest(origin['parameters'][key]['value']) for key, row in entries.items()):
            raise PlannerError('SOURCE_PARAMETER_MISMATCH', 'Параметры генератора изменены; сначала подготовьте и примите новый снимок')
    if not matched:
        raise PlannerError('SOURCE_PARAMETER_PREPARATION_REQUIRED', 'Для объявленных параметров нет соответствующего подготовленного входа')
    verify_bound_sources(service, project, revision, description, files, bindings)


def patch(description, files, values, bindings):
    from aps_app.code.project_source import symbol, module
    from aps_app.scripts.spec import validate_json_output
    validate_json_output(values, {'type': 'object'})
    description, entries = parse(description, files)
    if not values or set(values) - set(entries):
        fail('Выберите существующие параметры')
    replacements, renamed, orphaned = {}, {}, {}
    for identity, value in values.items():
        row = entries[identity]
        from aps_app.code.collection_overrides import patch_literal_by_id
        updated = patch_literal_by_id(row['_node'].value, value) if 'overrides' in row else patch_literal(row['_node'].value, value)
        replacements[row['_node']] = row['_node'].with_changes(value=updated)
        missing = Counter(comments(row['_node'].value)) - Counter(comments(updated))
        orphaned[row['_node']] = [cst.EmptyLine(comment=cst.Comment(comment)) for comment, count in missing.items() for _ in range(count)]
        for target in row.get('targets', []):
            if target['path'] == ['name']:
                old = row['value']
                if not isinstance(value, str) or not value or not isinstance(old, str) or not old or target['binding'] not in bindings:
                    fail('Имя новой версии должно быть непустой строкой с объявленным выходом')
                if old in renamed and renamed[old] != value:
                    fail('Одному объекту заданы разные новые имена')
                renamed[old] = value
    program = description['sections']['program']
    program_path, program_name = symbol(program['symbol'])
    input_changes = {alias: renamed[row['entity']] for alias, row in program['inputs'].items() if row['entity'] in renamed}
    if input_changes:
        from aps_app.code.project_source import parse as parse_program
        parse_program(description, files)  # Prove ownership before updating bound get_item literals.
    class Replace(cst.CSTTransformer):
        def __init__(self, path): self.path, self.functions = path, []
        def visit_FunctionDef(self, node):
            self.functions.append(node.name.value)
            return True
        def leave_FunctionDef(self, original, updated): self.functions.pop(); return updated
        def leave_SimpleStatementLine(self, original, updated):
            if len(original.body) == 1 and original.body[0] in orphaned:
                return updated.with_changes(leading_lines=(*updated.leading_lines, *orphaned[original.body[0]]))
            return updated
        def leave_Assign(self, original, updated):
            if original in replacements: return replacements[original]
            if (self.path == program_path and self.functions == [program_name] and len(original.targets) == 1 and isinstance(original.targets[0].target, cst.Name)
                    and original.targets[0].target.value in input_changes):
                from aps_app.code.project_source import _get_item
                alias = original.targets[0].target.value
                if _get_item(original.value, program['project_parameter']) == program['inputs'][alias]['entity']:
                    call = updated.value
                    return updated.with_changes(value=call.with_changes(args=[call.args[0].with_changes(value=patch_literal(call.args[0].value, input_changes[alias]))]))
            return updated
    updated_files = dict(files)
    modules = {row['source_map']['path']: row['_module'] for row in entries.values()}
    if input_changes and program_path not in modules: modules[program_path] = module(files[program_path])
    for path, mod in modules.items(): updated_files[path] = mod.visit(Replace(path)).code
    for alias, name in input_changes.items(): program['inputs'][alias]['entity'] = name
    target = description['sections'].get('goals', {}).get('target')
    if target and target['entity'] in renamed: target['entity'] = renamed[target['entity']]
    from aps_app.code.embedded import replace
    entry = symbol(description['entrypoint'])[0]
    updated_files[entry] = replace(updated_files[entry], description)
    _, checked = parse(description, updated_files)
    if any(digest(checked[key]['value']) != digest(value) for key, value in values.items()):
        fail('Не подтверждено обратное преобразование параметров')
    return description, updated_files, public(checked)
