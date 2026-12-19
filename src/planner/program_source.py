"""Describe a Python experiment from its executable input bindings."""

import ast


def project_program(name, *, inputs, region=None, world=False, observations=None,
                    generator=None, parameters=None, analysis=None, worlds=None,
                    dependencies=None, profile=None, graph_metadata=None):
    """Connect run_experiment(planner, project) to the board.

    A single world can be given by name. For multiple inputs, map each Python
    variable to the corresponding project object. A generator owns the declared
    inputs and parameters. For analysis, name a self-contained function that
    reads named results and returns a JSON report. Assign the result to PROJECT_CODE
    in main.py. Use worlds=True for world.py or map input aliases to module names.
    """
    names = {'world': inputs} if isinstance(inputs, str) else inputs
    bindings = {alias: {'entity': target} for alias, target in names.items()}
    program = {'symbol': 'main.py:run_experiment', 'projection': 'regions',
               'planner_parameter': 'planner', 'project_parameter': 'project',
               'graph_name': name, 'inputs': bindings}
    if profile is not None:
        program['profile'] = profile
    if graph_metadata is not None:
        program['graph_metadata'] = graph_metadata
    if region is not None:
        program['region'] = region
    sections = {'project': {'symbol': 'main.py:make_project', 'projection': 'snapshot',
                            'versions': 'INPUT_VERSIONS'}, 'program': program}
    if world:
        sections['world'] = {'symbol': 'main.py:make_world', 'projection': 'snapshot'}
    if analysis:
        symbol = analysis if ':' in analysis else 'main.py:' + analysis
        sections['analysis'] = {'symbol': symbol, 'projection': 'opaque'}
    if observations:
        sections['goals'] = {'symbol': 'main.py:make_observations', 'projection': 'collection',
                             'target': {'entity': observations, 'path': '/data/observations', 'id_field': 'id'}}
    manifest = {'format_id': 'aps-project-code-2.0', 'entrypoint': 'main.py:main', 'sections': sections}
    if worlds:
        modules = {'world': 'world'} if worlds is True else worlds
        if not isinstance(modules, dict):
            raise ValueError('Укажите имена модулей мира')
        manifest['physical_worlds'] = modules
        sections['project'].pop('versions')
    if dependencies:
        manifest['dependencies'] = dependencies
    if parameters:
        manifest['parameters'] = parameters
    if generator:
        paths = ['main.py', *(stem + '.py' for stem in manifest.get('physical_worlds', {}).values())]
        if analysis:
            paths.append(sections['analysis']['symbol'].split(':')[0])
        paths.extend(dependencies or [])
        manifest['generators'] = {generator: {'entrypoint': 'main.py', 'files': list(dict.fromkeys(paths)),
                                              'parameters': list(parameters or {})}}
        if not worlds:
            for alias, binding in bindings.items():
                binding['prepared'] = {'generator': generator, 'binding': alias}
    return manifest


def _invalid(message):
    from planner.errors import PlannerError
    raise PlannerError('PROJECT_MANIFEST_CONFLICT', message)


def _options(name='experiment', *, profile=None, graph_metadata=None, dependencies=None):
    if not isinstance(name, str) or not name.strip():
        _invalid('Укажите имя вычисления в @experiment')
    if dependencies is not None and (not isinstance(dependencies, list) or not all(
            isinstance(path, str) and path.endswith('.py') and path[:-3].isidentifier() for path in dependencies)):
        _invalid('Укажите Python-файлы из папки проекта в dependencies')
    if graph_metadata is not None and not isinstance(graph_metadata, dict):
        _invalid('Укажите словарь graph_metadata в @experiment')
    return dict(name=name, profile=profile, graph_metadata=graph_metadata, dependencies=list(dependencies or []))


def experiment(name='experiment', *, profile=None, graph_metadata=None, dependencies=None):
    """Name an ordinary run_experiment function without wrapping it or changing its calls."""
    options = _options(name, profile=profile, graph_metadata=graph_metadata, dependencies=dependencies)

    def decorate(function):
        function.__experiment__ = options
        return function
    return decorate


def _bindings(function):
    result = {}
    for stmt in function.body:
        if not isinstance(stmt, (ast.Assign, ast.AnnAssign)):
            continue
        call = stmt.value
        if not isinstance(call, ast.Call) or ast.unparse(call.func) != 'project.get_item':
            continue
        targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
        if (len(targets) != 1 or not isinstance(targets[0], ast.Name) or len(call.args) != 1 or call.keywords
                or not isinstance(call.args[0], ast.Constant) or not isinstance(call.args[0].value, str)
                or not call.args[0].value):
            _invalid("Запишите вход опыта как world = project.get_item('имя объекта')")
        alias = targets[0].id
        if alias in result or alias in ('planner', 'project'):
            _invalid('Выберите отдельное имя Python для каждого входа опыта')
        result[alias] = call.args[0].value
    return result


def program_bindings(program):
    """Read the same alias assignments for shell preparation and static board projection."""
    if isinstance(program, dict):
        return {key: row['entity'] for key, row in program['sections']['program']['inputs'].items()}
    from inspect import getsource
    from textwrap import dedent
    try:
        tree = ast.parse(dedent(getsource(program)))
    except (OSError, TypeError, SyntaxError):
        _invalid('Для подготовки нужна функция run_experiment в исходном файле проекта')
    if len(tree.body) != 1 or not isinstance(tree.body[0], ast.FunctionDef):
        _invalid('Укажите функцию run_experiment для подготовки входов')
    return _bindings(tree.body[0])


def _experiment_options(function):
    if not function.decorator_list:
        return _options()
    decorators = function.decorator_list
    call = decorators[0]
    if (len(decorators) != 1 or not isinstance(call, ast.Call) or ast.unparse(call.func) != 'experiment'
            or any(not item.arg for item in call.keywords) or len({kw.arg for kw in call.keywords}) != len(call.keywords)):
        _invalid('Укажите один декоратор @experiment с именованными параметрами')
    try:
        return _options(*(ast.literal_eval(arg) for arg in call.args),
                        **{item.arg: ast.literal_eval(item.value) for item in call.keywords})
    except (ValueError, TypeError):
        _invalid('Укажите имя и параметры @experiment явными значениями Python')


def _worlds(builder, bindings):
    last = builder.body[-1]
    if not (isinstance(last, ast.Return) and isinstance(last.value, ast.Call)
            and ast.unparse(last.value.func) == 'load_world_project'):
        return {}
    args = last.value.args
    if len(args) < 2 or ast.unparse(args[0]) != '__file__':
        _invalid('Передайте __file__ и имена модулей мира в load_world_project')
    paths = []
    for arg in args[1:]:
        if not (isinstance(arg, ast.Constant) and isinstance(arg.value, str) and arg.value.endswith('.py')):
            _invalid('Укажите имя Python-файла для каждого мира опыта')
        paths.append(arg.value[:-3])
    remaining = set(paths)
    if len(remaining) != len(paths):
        _invalid('Укажите отдельный файл для каждого мира опыта')
    worlds = {}
    for alias in bindings:
        stem = 'world' if alias == 'world' else alias + '_world'
        while stem not in remaining and any(path.startswith(stem + '_world') for path in remaining):
            stem += '_world'
        if stem in remaining:
            worlds[alias] = stem
            remaining.remove(stem)
    if remaining:
        _invalid('Свяжите каждый файл мира с именованным входом опыта')
    return worlds


def _local_file(node):
    """Recognize only run_path(str(Path(__file__).with_name('…py')))."""
    if not (isinstance(node, ast.Call) and ast.unparse(node.func) == 'run_path'
            and len(node.args) == 1 and not node.keywords):
        return None
    wrapped = node.args[0]
    if (isinstance(wrapped, ast.Call) and ast.unparse(wrapped.func) == 'str'
            and len(wrapped.args) == 1 and not wrapped.keywords):
        wrapped = wrapped.args[0]
    if not (isinstance(wrapped, ast.Call) and ast.unparse(wrapped.func) == 'Path(__file__).with_name'
            and len(wrapped.args) == 1 and not wrapped.keywords and isinstance(wrapped.args[0], ast.Constant)):
        _invalid('Подключите соседний модуль через Path(__file__).with_name')
    path = wrapped.args[0].value
    if not isinstance(path, str) or not path.endswith('.py') or not path[:-3].isidentifier():
        _invalid('Подключите Python-файл из той же папки проекта')
    return path


def experiment_program(text):
    """Infer an executable project's description from main.py, without importing the module."""
    tree = ast.parse(text)
    required = {'run_experiment', 'make_project', 'main'}
    definitions = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in required]
    functions = {fn.name: fn for fn in definitions}
    assignments = [n for n in tree.body if isinstance(n, (ast.Assign, ast.AnnAssign))]
    variables = {target.id for stmt in assignments
                 for target in (stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target])
                 if isinstance(target, ast.Name)}
    if 'PROJECT_CODE' in variables or functions.keys() != required:
        return None
    if len(definitions) != len(functions):
        _invalid('В файле нужны уникальные имена функций проекта')
    analysis = None
    dependencies = []
    for stmt in assignments:
        targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
        item = stmt.value
        path = _local_file(item.value if isinstance(item, ast.Subscript) else item)
        if path is not None:
            if (isinstance(item, ast.Subscript) and isinstance(item.slice, ast.Constant)
                    and item.slice.value == 'compare' and ast.unparse(targets[0]) == 'compare'):
                analysis = path + ':compare'
            else:
                dependencies.append(path)
    fn = functions['run_experiment']
    if ([a.arg for a in fn.args.args] != ['planner', 'project'] or fn.args.posonlyargs or fn.args.kwonlyargs
            or fn.args.defaults or fn.args.vararg or fn.args.kwarg):
        _invalid('Объявите def run_experiment(planner, project)')
    options = _experiment_options(fn)
    options['dependencies'] = list(dict.fromkeys(options['dependencies'] + dependencies))
    bindings = _bindings(fn)
    worlds = _worlds(functions['make_project'], bindings)
    generator = None
    statements = list(tree.body)
    for stmt in tree.body:
        if isinstance(stmt, ast.If) and ast.unparse(stmt.test) == "__name__ == '__main__'":
            statements.extend(stmt.body)
    for statement in statements:
        call = statement.value if isinstance(statement, ast.Expr) else None
        if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id == 'run_world_program'
                and [ast.unparse(arg) for arg in call.args] == ['main', 'make_project', 'run_experiment']):
            continue
        for item in call.keywords:
            if item.arg == 'generator':
                if (generator is not None or not isinstance(item.value, ast.Constant)
                        or not isinstance(item.value.value, str) or not item.value.value):
                    _invalid('Укажите одно имя генератора в run_world_program')
                generator = item.value.value
    result = project_program(**options, inputs=bindings, region='calculation', worlds=worlds,
                             analysis=analysis, generator=generator)
    if 'INPUT_VERSIONS' not in variables:
        result['sections']['project'].pop('versions', None)
    return result


def valid_parameter_path_part(part):
    """Accept an object key, a nonnegative index, or one named-record selector."""
    if isinstance(part, dict) and len(part) == 1:
        name, value = next(iter(part.items()))
        return all(isinstance(item, str) and item for item in (name, value))
    return type(part) is str or type(part) is int and part >= 0


def resolve_parameter_target(entity, path):
    """Resolve a named record in this exact snapshot, for both reading and access control."""
    from planner.errors import PlannerError

    value, resolved = entity, []
    try:
        for step in path:
            if not valid_parameter_path_part(step):
                raise KeyError(step)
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


def object_name(source, binding, *, title):
    """Expose the name of a prepared world or model."""
    return {'symbol': 'main.py:' + source, 'title': title,
            'targets': [{'binding': binding, 'path': ['name']}]}


def instrument_title(source, instrument, *, model='physical', world='world'):
    """Edit the same installed instrument in the physical model and on the board."""
    return {'symbol': 'main.py:' + source, 'title': 'Название прибора', 'targets': [
        {'binding': model, 'path': ['scenario', 'config', 'system_instruments', instrument, 'title']},
        {'binding': world, 'path': ['data', 'components', {'id': instrument}, 'title']},
    ]}


def radiometer_sefd(source, *, model='physical', parameter='sefd'):
    """Expose a radiometer's flux density in Jy by its calibration parameter ID."""
    return {'symbol': 'main.py:' + source, 'title': 'Эквивалентная плотность потока системы',
            'unit': 'Jy', 'targets': [{'binding': model, 'path': [
                'scenario', 'config', 'science', 'radiometer', 'parameter_registry',
                'parameters', {'parameter_id': parameter}, 'value',
            ]}]}


def observation_times(source, *, world='world'):
    """Expose changes to the observing program by scan ID."""
    return {'symbol': 'main.py:' + source, 'title': 'Правки экспозиций',
            'overrides': {'binding': world, 'path': ['data', 'observations'], 'id_field': 'id'}}


def surface_coordinate(source, *, model, polygon, axis, title):
    """Expose one body-frame coordinate of a polygon in the native SOAP geometry."""
    if type(polygon) is not int or polygon < 0 or axis not in ('x', 'y', 'z'):
        raise ValueError('Укажите номер грани и ось x, y или z')
    return {'symbol': 'main.py:' + source, 'title': title, 'unit': 'm', 'targets': [
        {'binding': model, 'path': ['scenario', 'config', 'soap_payload', 'geometry',
                                    'polygons', 'parameters', polygon, 'position', 'xyz'.index(axis)]},
    ]}


# Only these constructors describe editable fields in a portable project declaration.
PARAMETER_FIELDS = {field.__name__: field for field in (
    object_name, instrument_title, radiometer_sefd, observation_times, surface_coordinate,
)}
