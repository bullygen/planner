"""Synchronize concrete ExperimentIntent inputs used without a system world."""

import ast

import libcst as cst

from aps_app.projects.code.managed import literal, orphaned_comments, patch_literal
from aps_app.projects.code.embedded import module
from aps_app.projects.code.project_source import function
from planner.domain import ExperimentIntent, MissionProject
from planner.errors import PlannerError
from planner.plugins.experiment.world.modules import selection


def _snapshot(description, files):
    """Recognize the executable literal form. Other Python builders remain opaque."""
    role = description['sections'].get('project', {})
    if (description.get('physical_worlds') or role.get('versions') or role.get('symbol') != 'main.py:make_project'
            or 'MissionProject' not in files.get('main.py', '')):
        return None
    mod = module(files['main.py'])
    fn = function(mod, 'make_project')
    if not isinstance(fn.body, cst.IndentedBlock) or fn.decorators or fn.asynchronous or mod.code_for_node(fn.params).strip():
        return None
    line = fn.body.body[0]
    if not isinstance(line, cst.SimpleStatementLine) or len(line.body) != 1:
        return None
    first = line.body[0]
    if isinstance(first, cst.Assign):
        if len(first.targets) != 1 or not first.targets[0].target.deep_equals(cst.Name('project')):
            return None
    elif not isinstance(first, cst.Return) or len(fn.body.body) != 1:
        return None
    call = line.body[0].value
    if not (isinstance(call, cst.Call) and cst.helpers.get_full_name_for_node(call.func) == 'MissionProject.from_dict'
            and len(call.args) == 1 and not call.args[0].star and not call.args[0].keyword
            and isinstance(call.args[0].value, cst.Dict)):
        return None
    node = call.args[0].value
    data = literal(node)
    items = data.get('items')
    if (not isinstance(items, dict) or not items or set(data) - {'name', 'items', 'type'}
            or data.get('type', 'MissionProject') != 'MissionProject'
            or not isinstance(data.get('name'), str) or not data['name']):
        raise PlannerError('SOURCE_INPUT_INVALID', 'Задайте имя проекта и непустой словарь его моделей')
    project = MissionProject(name=data['name'])
    for name, row in items.items():
        if (not isinstance(row, dict) or row.get('type') != 'ExperimentIntent'
                or row.get('name') != name or name == 'metadata'):
            raise PlannerError('SOURCE_INPUT_INVALID', 'Для прямого входа укажите именованную модель ExperimentIntent')
        try:
            project.add_item(ExperimentIntent.from_dict(row))
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            raise PlannerError('SOURCE_INPUT_INVALID', 'Проверьте параметры модели', object_name=name) from error
    if isinstance(first, cst.Assign):
        tree = ast.parse(files['main.py'])
        builder, = [f for f in tree.body if isinstance(f, ast.FunctionDef) and f.name == 'make_project']
        match builder.body[-1]:
            case ast.Return(value=ast.Name(id='project')):
                pass
            case _:
                return None
        targets = {}
        for stmt in builder.body[1:-1]:
            if not selection(tree, stmt, project, targets, {}, owner='project'):
                raise PlannerError('SOURCE_INPUT_INVALID', 'После создания проекта выберите модели и их модули через use')
    return mod, fn, node, {**data, 'items': project.to_dict()['items']}


def read(description, files, bindings):
    found = _snapshot(description, files)
    if found is None:
        return None
    items = found[3]['items']
    if set(items) != set(bindings.values()):
        raise PlannerError('SOURCE_BINDINGS_MISMATCH', 'Свяжите все модели проекта через project.get_item')
    return items


def write(description, files, models):
    mod, fn, node, data = _snapshot(description, files)
    if models == data['items']:
        return files
    updated = patch_literal(node, {**data, 'items': models})
    line = fn.body.body[0].deep_replace(node, updated)
    if isinstance(line.body[0], cst.Assign):
        line = line.with_changes(body=[cst.Return(line.body[0].value)])
    body = fn.body.with_changes(body=[line])
    keep = orphaned_comments(fn.body, body)
    new = line.with_changes(leading_lines=(*line.leading_lines, *keep))
    return {**files, 'main.py': mod.deep_replace(fn.body, body.with_changes(body=[new])).code}


def verify(description, files, bindings, project):
    for name, data in (read(description, files, bindings) or {}).items():
        model = project.get_item(name)
        if model is None or model.to_dict() != data:
            raise PlannerError('SOURCE_BINDINGS_MISMATCH', 'Примените изменения модели в IDE', object_name=name)
