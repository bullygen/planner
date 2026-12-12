"""Explicit literal parameters and their declared snapshot fields, never Python execution."""

import json

import libcst as cst
from libcst.metadata import MetadataWrapper, PositionProvider

from aps_app.code.managed import orphaned_comments, literal, patch_literal, source_hash
from aps_app.code.project_manifest import parameter_error as fail, manifest, symbol
from planner.errors import PlannerError
from planner.program_source import resolve_parameter_target
from planner.domain.content import digest


def parse(description, files, *, selected=None):
    from aps_app.code.project_source import module, function, writes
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
    def target_value(target):
        name = bindings.get(target['binding'])
        return resolve_parameter_target(by_name.get(name), target['path'])[1]
    for identity, spec in entries.items():
        for target in spec.get('targets', []):
            value = target_value(target)
            if digest(value) != digest(spec['value']):
                raise PlannerError('SOURCE_PARAMETER_MISMATCH', 'Значение снимка не совпадает с литералом кода', parameter=identity)
        if 'overrides' in spec:
            from planner.domain.collection_overrides import apply_record_overrides
            if collections is None or identity not in collections:
                raise PlannerError('SOURCE_COLLECTION_BASE_REQUIRED', 'Нужна исходная коллекция генератора', parameter=identity)
            expected = apply_record_overrides(collections[identity], spec['value'], id_field=spec['overrides']['id_field'])
            if digest(target_value(spec['overrides'])) != digest(expected):
                raise PlannerError('SOURCE_COLLECTION_MISMATCH', 'Выход генератора не соответствует переопределениям', parameter=identity)


def verify_bound_inputs(service, project, revision, snapshot, description, files, bindings, *, connection):
    """A parameterized program cannot silently run against older field values."""
    from aps_app.code.input_versions import verify as verify_versions
    verify_versions(description, files, snapshot)
    if description.get('physical_worlds'):
        from aps_app.code.physical_sources import verify_worlds
        verify_worlds(description, files, bindings, snapshot)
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
    from aps_app.code.project_source import parse as parse_program, rewrite_inputs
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
        orphaned[row['_node']] = orphaned_comments(row['_node'].value, updated)
        for target in row.get('targets', []):
            if target['path'] == ['name']:
                old = row['value']
                if not isinstance(value, str) or not value or not isinstance(old, str) or not old or target['binding'] not in bindings:
                    fail('Имя новой версии должно быть непустой строкой с объявленным выходом')
                if old in renamed and renamed[old] != value:
                    fail('Одному объекту заданы разные новые имена')
                renamed[old] = value

    class Replace(cst.CSTTransformer):
        def leave_SimpleStatementLine(self, original, updated):
            if len(original.body) == 1 and original.body[0] in orphaned:
                return updated.with_changes(leading_lines=(*updated.leading_lines, *orphaned[original.body[0]]))
            return updated
        def leave_Assign(self, original, updated):
            return replacements.get(original, updated)

    updated_files = dict(files)
    modules = {row['source_map']['path']: row['_module'] for row in entries.values()}
    for path, mod in modules.items():
        updated_files[path] = mod.visit(Replace()).code
    inputs = description['sections']['program']['inputs']
    if any(row['entity'] in renamed for row in inputs.values()):
        program = parse_program(description, updated_files)
        names = {alias: renamed.get(name, name) for alias, name in program.bindings.items()}
        rewrite_inputs(program, names, description, updated_files)
    target = description['sections'].get('goals', {}).get('target')
    if target and target['entity'] in renamed:
        target['entity'] = renamed[target['entity']]
    from aps_app.code.embedded import replace
    entry = symbol(description['entrypoint'])[0]
    updated_files[entry] = replace(updated_files[entry], description)
    _, checked = parse(description, updated_files)
    if any(digest(checked[key]['value']) != digest(value) for key, value in values.items()):
        fail('Не подтверждено обратное преобразование параметров')
    return description, updated_files, public(checked)
