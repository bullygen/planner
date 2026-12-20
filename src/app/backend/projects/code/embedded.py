"""Read executable planner calls and generator options without importing user Python."""

import ast

import libcst as cst

from aps_app.projects.code.managed import orphaned_comments, expression, literal, parse_module, patch_literal
from aps_app.projects.code.project_manifest import FORMAT, manifest
from aps_app.workspaces.source.git import text_file
from planner.errors import PlannerError


def module(text, path=None):
    return parse_module(text_file(text), path=path)


def _arguments(call, *, fields=False):
    args, kwargs = [], {}
    for arg in call.args:
        if arg.star or arg.keyword and arg.keyword.value in kwargs:
            raise PlannerError('PROJECT_MANIFEST_CONFLICT', 'Укажите каждый аргумент явно и один раз')
        if arg.keyword:
            key = arg.keyword.value
            kwargs[key] = _parameter_fields(arg.value) if fields and key == 'parameters' else literal(arg.value)
        else:
            args.append(literal(arg.value))
    return args, kwargs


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
        args, kwargs = _arguments(call)
        try:
            fields[key] = PARAMETER_FIELDS[call.func.value](*args, **kwargs)
        except (ValueError, TypeError) as error:
            raise PlannerError('PROJECT_MANIFEST_CONFLICT', 'Неверное объявление поля', field=key) from error
    return fields


def _get_item(node, project_name):
    if (isinstance(node, cst.Call) and isinstance(node.func, cst.Attribute)
            and isinstance(node.func.value, cst.Name) and node.func.value.value == project_name
            and node.func.attr.value == 'get_item' and len(node.args) == 1
            and not node.args[0].keyword and not node.args[0].star):
        value = literal(node.args[0].value)
        if isinstance(value, str) and value: return value
    return None


def experiment_description(bindings, name, graph_metadata=None, dependencies=None):
    from planner.program_source import program_section
    program = program_section(name, bindings, region='calculation', graph_metadata=graph_metadata)
    desc = {'format_id': FORMAT, 'entrypoint': program['symbol'], 'sections': {'program': program}}
    if dependencies:
        desc['dependencies'] = dependencies
    return desc


def snapshot_builder(desc, versioned):
    desc['entrypoint'] = 'main.py:main'
    project = {'symbol': 'main.py:make_project', 'projection': 'snapshot'}
    if versioned:
        project['versions'] = 'INPUT_VERSIONS'
    desc['sections']['project'] = project


def _experiment(mod, versioned):
    from planner.program_source import experiment_options
    functions = [node for node in mod.body if isinstance(node, cst.FunctionDef)]
    selected = [fn for fn in functions if fn.name.value == 'run_experiment']
    if not selected or (not selected[0].decorators and len(functions) > 1):
        return None
    fn = selected[0]
    params = fn.params
    if (len(selected) != 1 or fn.asynchronous or not isinstance(fn.body, cst.IndentedBlock)
            or [p.name.value for p in params.params] != ['planner', 'project'] or params.kwonly_params
            or params.posonly_params or params.star_kwarg or isinstance(params.star_arg, cst.Param)
            or any(p.default for p in params.params)):
        raise PlannerError('PROJECT_MANIFEST_CONFLICT', 'Объявите одну функцию run_experiment(planner, project)')
    args, kwargs = [], {}
    if fn.decorators:
        call = fn.decorators[0].decorator
        if len(fn.decorators) != 1 or not isinstance(call, cst.Call) or not isinstance(call.func, cst.Name) or call.func.value != 'experiment':
            raise PlannerError('PROJECT_MANIFEST_CONFLICT', 'Укажите один декоратор @experiment')
        args, kwargs = _arguments(call)
    try:
        options = experiment_options(*args, **kwargs)
    except TypeError as error:
        raise PlannerError('PROJECT_MANIFEST_CONFLICT', 'Проверьте параметры @experiment') from error
    bindings = {}
    for line in fn.body.body:
        if not isinstance(line, cst.SimpleStatementLine):
            continue
        for item in line.body:
            if not isinstance(item, cst.Assign) or (target := _get_item(item.value, 'project')) is None:
                continue
            alias = item.targets[0].target
            if len(item.targets) != 1 or not isinstance(alias, cst.Name) or alias.value in bindings:
                raise PlannerError('PROJECT_MANIFEST_CONFLICT', 'Укажите отдельное имя для каждого входа')
            bindings[alias.value] = target
    worlds = options.pop('worlds')
    desc = experiment_description(bindings, **options)
    if worlds is None and bindings and len(functions) == 1:
        worlds = {'world' if 'world' in bindings else next(iter(bindings)): 'world'}
    if worlds:
        desc['physical_worlds'] = worlds
    else:
        snapshot_builder(desc, versioned)
    return mod, fn, None, manifest(desc)


def declaration(text):
    if not isinstance(text, str) or ('PROJECT_CODE' not in text and 'run_experiment' not in text):
        return None
    mod = module(text, path='main.py')
    found = []
    versioned = False
    for line in mod.body:
        if not isinstance(line, cst.SimpleStatementLine):
            continue
        for stmt in line.body:
            if not isinstance(stmt, cst.Assign) or len(stmt.targets) != 1 or not isinstance(stmt.targets[0].target, cst.Name):
                continue
            key = stmt.targets[0].target.value
            if key == 'INPUT_VERSIONS':
                versioned = True
            if key == 'PROJECT_CODE':
                found.append((line, stmt))
    if not found:
        return _experiment(mod, versioned)
    if len(found) != 1:
        raise PlannerError('PROJECT_MANIFEST_CONFLICT', 'Нужна одна декларация PROJECT_CODE')
    (line, stmt), = found
    node = stmt.value
    if isinstance(node, cst.Call) and isinstance(node.func, cst.Name) and node.func.value == 'project_program':
        from planner.program_source import project_program
        args, options = _arguments(node, fields=True)
        if len(args) != 1:
            raise PlannerError('PROJECT_MANIFEST_CONFLICT', 'Укажите имя графа первым аргументом')
        try:
            value = project_program(args[0], **options)
        except (TypeError, ValueError, AttributeError) as error:
            raise PlannerError('PROJECT_MANIFEST_CONFLICT', 'Проверьте параметры project_program') from error
    elif isinstance(node, cst.Dict) and any(isinstance(item, cst.DictElement) and isinstance(item.key, cst.SimpleString)
            and item.key.evaluated_value == 'format_id' and isinstance(item.value, cst.SimpleString)
            and item.value.evaluated_value == FORMAT for item in node.elements):
        value = literal(node)
    else:
        return None
    return mod, line, stmt, manifest(value)


def _instruments(text):
    """Follow literal world.use calls in make_world, without importing the instrument."""
    from planner.plugins.experiment.world.templates import filename

    if not text or 'use' not in text:
        return
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError):
        return  # The world reader reports incomplete drafts at validation.
    for fn in tree.body:
        if not isinstance(fn, ast.FunctionDef) or fn.name != 'make_world':
            continue
        for stmt in fn.body:
            call = stmt.value if isinstance(stmt, ast.Expr) else None
            if (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
                    and isinstance(call.func.value, ast.Name) and call.func.value.id == 'world'
                    and call.func.attr == 'use' and len(call.args) == 1 and isinstance(call.args[0], ast.Constant)):
                yield filename(call.args[0].value)


def read_manifest(paths, content):
    return project_header(paths, content)[1]


def project_header(paths, content):
    """Read the entry module and the declared project together, without importing it."""
    if 'main.py' not in paths or not (found := declaration(content('main.py'))):
        return None, None
    main, _, assignment, description = found
    if assignment is not None:
        return main, description
    extra = []
    if 'variants.py' in paths and 'variants.py' not in description.get('dependencies', ()):
        from aps_app.projects.code.population import has_search
        study = content('variants.py')
        if study and 'L1_SEARCH' in study and has_search(study):
            extra.append('variants.py')
    for stem in description.get('physical_worlds', {}).values():
        path = stem + '.py'
        if path not in paths:
            continue
        for name in _instruments(content(path)):
            if name in description.get('dependencies', ()) or name in extra:
                continue
            if name not in paths:
                raise PlannerError('WORLD_DEPENDENCY_MISSING', f'Добавьте {name}, указанный в {path}')
            extra.append(name)
    if extra:
        description.setdefault('dependencies', []).extend(extra)
        description = manifest(description)
    return main, description


def _rename_experiment(mod, fn, description):
    """Edit only the experiment identity and nondefault planner settings."""
    program = description['sections']['program']
    options = {'graph_metadata': program['graph_metadata']} if 'graph_metadata' in program else {}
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
    imported = cst.parse_statement('from planner import experiment\n')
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
        if found[3]['sections']['program'] == description['sections']['program']:
            return text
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
