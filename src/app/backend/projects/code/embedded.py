"""Read executable planner calls and generator options without importing user Python."""

import libcst as cst

from aps_app.projects.code.managed import orphaned_comments, expression, literal, parse_module, patch_literal
from aps_app.projects.code.project_manifest import FORMAT, manifest, symbol
from aps_app.workspaces.source.git import text_file
from planner.errors import PlannerError


def module(text):
    return parse_module(text_file(text))


def _parameter_fields(node):
    """Read field declarations using the public planner vocabulary and literal arguments."""
    from planner.program_source import PARAMETER_FIELDS
    if not isinstance(node, cst.Dict):
        return literal(node)
    fields = {}
    for entry in node.elements:
        if not isinstance(entry, cst.DictElement):
            raise PlannerError('PROJECT_MANIFEST_CONFLICT', 'Укажите каждое поле отдельно')
        key = literal(entry.key)
        if not isinstance(key, str) or key in fields:
            raise PlannerError('PROJECT_MANIFEST_CONFLICT', 'У каждого поля должно быть своё имя')
        call = entry.value
        if not isinstance(call, cst.Call):
            fields[key] = literal(call)
            continue
        if not isinstance(call.func, cst.Name) or call.func.value not in PARAMETER_FIELDS:
            raise PlannerError('PROJECT_MANIFEST_CONFLICT', 'Неизвестный тип редактируемого поля')
        args, kwargs = [], {}
        for arg in call.args:
            if arg.star or arg.keyword and arg.keyword.value in kwargs:
                raise PlannerError('PROJECT_MANIFEST_CONFLICT', 'Укажите параметры поля явно')
            value = literal(arg.value)
            if arg.keyword:
                kwargs[arg.keyword.value] = value
            else:
                args.append(value)
        try:
            fields[key] = PARAMETER_FIELDS[call.func.value](*args, **kwargs)
        except (ValueError, TypeError) as error:
            raise PlannerError('PROJECT_MANIFEST_CONFLICT', 'Неверное объявление поля', field=key) from error
    return fields


def declaration(text):
    if not isinstance(text, str) or ('PROJECT_CODE' not in text and 'run_experiment' not in text):
        return None
    mod = module(text)
    found = []
    assignments = 0
    for line in mod.body:
        if not isinstance(line, cst.SimpleStatementLine):
            continue
        for stmt in line.body:
            if (isinstance(stmt, cst.Assign) and len(stmt.targets) == 1
                    and isinstance(stmt.targets[0].target, cst.Name) and stmt.targets[0].target.value == 'PROJECT_CODE'):
                assignments += 1
                call = stmt.value
                if isinstance(call, cst.Call) and isinstance(call.func, cst.Name) and call.func.value == 'project_program':
                    from planner.program_source import project_program
                    if not call.args or call.args[0].keyword or call.args[0].star:
                        raise PlannerError('PROJECT_MANIFEST_CONFLICT', 'Укажите имя графа первым аргументом')
                    options = {}
                    for arg in call.args[1:]:
                        if arg.star or not isinstance(arg.keyword, cst.Name) or arg.keyword.value in options:
                            raise PlannerError('PROJECT_MANIFEST_CONFLICT', 'Укажите каждый параметр графа по имени')
                        key = arg.keyword.value
                        options[key] = _parameter_fields(arg.value) if key == 'parameters' else literal(arg.value)
                    try:
                        value = project_program(literal(call.args[0].value), **options)
                        found.append((mod, line, stmt, manifest(value)))
                    except (TypeError, ValueError, AttributeError) as error:
                        raise PlannerError('PROJECT_MANIFEST_CONFLICT', 'Проверьте параметры project_program') from error
                    continue
                if not isinstance(stmt.value, cst.Dict):
                    continue
                if not any(isinstance(item, cst.DictElement) and isinstance(item.key, cst.SimpleString)
                           and item.key.evaluated_value == 'format_id' and isinstance(item.value, cst.SimpleString)
                           and item.value.evaluated_value == FORMAT for item in stmt.value.elements):
                    continue
                value = literal(stmt.value)
                if isinstance(value, dict) and value.get('format_id') == FORMAT:
                    found.append((mod, line, stmt, manifest(value)))
    if not assignments:
        from planner.program_source import experiment_program
        description = experiment_program(text)
        if description is not None:
            fn, = [node for node in mod.body if isinstance(node, cst.FunctionDef) and node.name.value == 'run_experiment']
            return mod, fn, None, manifest(description)
    if found and assignments != 1:
        raise PlannerError('PROJECT_MANIFEST_CONFLICT', 'Нужна одна декларация PROJECT_CODE')
    return found[0] if found else None


def read_manifest(paths, content):
    """Read the project declaration in main.py without importing it."""
    if 'main.py' in paths and (found := declaration(content('main.py'))):
        return found[3]
    return None


def _rename_experiment(mod, fn, description):
    """Edit only the experiment identity and nondefault planner settings."""
    program = description['sections']['program']
    options = {key: program[key] for key in ('profile', 'graph_metadata') if key in program}
    name = program['graph_name']
    if fn.decorators:
        decorator, = fn.decorators
        call = decorator.decorator
        args = []
        if not any(arg.keyword is None or arg.keyword.value == 'name' for arg in call.args):
            args.append(cst.Arg(expression(name)))
        for arg in call.args:
            key = arg.keyword.value if arg.keyword else 'name'
            if key == 'name':
                arg = arg.with_changes(value=patch_literal(arg.value, name))
            if key in options:
                arg = arg.with_changes(value=patch_literal(arg.value, options.pop(key)))
            args.append(arg)
        args.extend(cst.Arg(expression(value), keyword=cst.Name(key)) for key, value in options.items())
        return mod.deep_replace(call, call.with_changes(args=args)).code
    args = [cst.Arg(expression(name)), *(cst.Arg(expression(v), keyword=cst.Name(k)) for k, v in options.items())]
    decorator = cst.Decorator(cst.Call(cst.Name('experiment'), args))
    imported = cst.parse_statement('from planner.program_source import experiment\n')
    body = []
    for node in mod.body:
        if node is fn:
            body.extend([imported, fn.with_changes(decorators=[decorator])])
        else:
            body.append(node)
    return mod.with_changes(body=body).code


def replace(text, description):
    found = declaration(text)
    if not found or found[3] == description:
        return text
    mod, line, assignment, _ = found
    if assignment is None:
        return _rename_experiment(mod, line, description)
    if isinstance(assignment.value, cst.Call):
        from copy import deepcopy
        program = description['sections']['program']
        prior = deepcopy(found[3])
        prior['sections']['program'].update(graph_name=program['graph_name'], inputs=program['inputs'])
        goals = description['sections'].get('goals', {}).get('target')
        if goals and 'goals' in prior['sections']:
            prior['sections']['goals']['target']['entity'] = goals['entity']
        names = {alias: row['entity'] for alias, row in program['inputs'].items()}
        args = []
        for i, arg in enumerate(assignment.value.args):
            if i == 0:
                arg = arg.with_changes(value=patch_literal(arg.value, program['graph_name']))
            elif arg.keyword.value == 'inputs':
                compact = names['world'] if isinstance(arg.value, cst.SimpleString) and set(names) == {'world'} else names
                arg = arg.with_changes(value=patch_literal(arg.value, compact))
            elif arg.keyword.value == 'observations' and goals:
                arg = arg.with_changes(value=patch_literal(arg.value, goals['entity']))
            args.append(arg)
        # Explicit declarations can use other modules or bindings outside this shorthand.
        value = assignment.value.with_changes(args=args)
        candidate = mod.deep_replace(assignment.value, value).code
        if prior == description and declaration(candidate)[3] == description:
            return candidate
        value = expression(description)
    else:
        value = patch_literal(assignment.value, description, keep_key_order=True)
    preserved = orphaned_comments(assignment.value, value)
    updated = line.with_changes(leading_lines=(*line.leading_lines, *preserved),
        body=[stmt.with_changes(value=value) if stmt is assignment else stmt for stmt in line.body])
    return mod.deep_replace(line, updated).code


def check(description, files):
    entry = symbol(description['entrypoint'])[0]
    found = declaration(files.get(entry))
    if not found or found[3] != description:
        raise PlannerError('PROJECT_MANIFEST_CONFLICT', 'Сверьте функции построения проекта и run_experiment')
