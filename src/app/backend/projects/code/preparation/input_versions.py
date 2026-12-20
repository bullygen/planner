"""Round-trip explicitly declared physical input snapshots without invoking their Python builder."""

import libcst as cst

from aps_app.projects.code.managed import orphaned_comments, literal, patch_literal
from aps_app.projects.code.embedded import module
from aps_app.projects.code.project_source import symbol
from planner.errors import PlannerError
from planner.client.project_inputs import version_changes, version_data


def read(description, files):
    role = description['sections'].get('project', {})
    variable = role.get('versions')
    if not variable:
        return None
    path, _ = symbol(role['symbol'])
    mod = module(files[path])
    found = [(line, stmt) for line in mod.body if isinstance(line, cst.SimpleStatementLine)
             for stmt in line.body if isinstance(stmt, cst.Assign) and len(stmt.targets) == 1
             and isinstance(stmt.targets[0].target, cst.Name) and stmt.targets[0].target.value == variable]
    if len(found) != 1:
        raise PlannerError('SOURCE_INPUT_INVALID', 'Нужен один объявленный словарь версий входов')
    line, stmt = found[0]
    versions = literal(stmt.value)
    if not isinstance(versions, dict):
        raise PlannerError('SOURCE_INPUT_INVALID', 'Нужен словарь версий входов')
    for name, spec in versions.items():
        if isinstance(spec, dict) and set(spec) == {'base','changes'}:
            if isinstance(spec['base'], str) and spec['base'] != name and isinstance(spec['changes'], list) and all(
                    isinstance(row, list) and len(row) == 2 and isinstance(row[0], list) and row[0]
                    and all(type(part) in (str,int) and (type(part) is str or part >= 0) for part in row[0]) for row in spec['changes']):
                continue
        elif isinstance(spec, dict) and set(spec) == {'snapshot'}:
            data = spec['snapshot']
            if isinstance(data, dict) and data.get('name') == name and data.get('type') in ('ExperimentIntent','DataProduct'):
                continue
        raise PlannerError('SOURCE_INPUT_INVALID', 'Нужна базовая версия с изменениями либо полный снимок')
    return path, mod, line, stmt, versions


def verify(description, files, project):
    parsed = read(description, files)
    if parsed:
        for name, spec in parsed[-1].items():
            value = version_data(spec, project.get_item)
            obj = project.get_item(name)
            if obj is None or obj.to_dict() != value:
                raise PlannerError('SOURCE_PREPARATION_STALE', 'Подготовьте и примите новую версию входа', object_name=name)


def export(description, files, before, after, get):
    if before != after:
        from aps_app.projects.code.preparation import direct_models
        if direct_models.read(description, files, before):
            return direct_models.write(description, files, {name: get(name) for name in after.values()})
    parsed = read(description, files)
    if not parsed:
        return files
    path, mod, line, stmt, versions = parsed
    updated = dict(versions)
    def native_inputs(item):
        rows = item.get('data', {}).get('model_bindings', []) if item.get('format_id') == 'experiment-system-1.0' else []
        return {row['component_id']: row['input_ref'] for row in rows}

    def record(name, base):
        data = get(name)
        if data['type'] not in ('ExperimentIntent', 'DataProduct'):
            return
        old = get(base) if base else None
        if old and old['type'] == data['type'] and old.get('format_id') == data.get('format_id'):
            updated[name] = {'base': base, 'changes': version_changes(old, data)}
        else:
            updated[name] = {'snapshot': data}

    for alias, name in after.items():
        if not isinstance(name, str) or not name:
            raise PlannerError('SOURCE_BINDINGS_INVALID', 'Требуется имя версии входа')
        if before[alias] == name:
            continue
        old_models = native_inputs(get(before[alias]))
        new_models = native_inputs(get(name))
        for dependency in sorted(set(new_models.values()) - set(old_models.values())):
            bases = {old_models[key] for key in new_models if key in old_models and new_models[key] == dependency}
            record(dependency, next(iter(bases)) if len(bases) == 1 else None)
        record(name, before[alias])
    if versions == updated:
        return files
    value = patch_literal(stmt.value, updated)
    keep = orphaned_comments(stmt.value, value)
    new = line.with_changes(body=[s.with_changes(value=value) if s is stmt else s for s in line.body],
                            leading_lines=(*line.leading_lines, *keep))
    return {**files, path: mod.deep_replace(line, new).code}
