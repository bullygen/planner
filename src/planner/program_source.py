"""Describe the editable region of a single-file observing program."""


def project_program(name, *, inputs, region=None, world=False, observations=None,
                    generator=None, parameters=None, analysis=None):
    """Connect run_experiment(planner, project) to the board.

    A single world can be given by name. For multiple inputs, map each Python
    variable to the corresponding project object. A generator owns the declared
    inputs and parameters. For analysis, name a self-contained function that
    reads named results and returns a JSON report. Save the manifest as aps-project.json.
    """
    names = {'world': inputs} if isinstance(inputs, str) else inputs
    bindings = {alias: {'entity': target} for alias, target in names.items()}
    program = {'symbol': 'main.py:run_experiment', 'projection': 'regions',
               'planner_parameter': 'planner', 'project_parameter': 'project',
               'graph_name': name, 'inputs': bindings}
    if region is not None:
        program['region'] = region
    sections = {'project': {'symbol': 'main.py:make_project', 'projection': 'snapshot',
                            'versions': 'INPUT_VERSIONS'}, 'program': program}
    if world:
        sections['world'] = {'symbol': 'main.py:make_world', 'projection': 'snapshot'}
    if analysis:
        sections['analysis'] = {'symbol': 'main.py:' + analysis, 'projection': 'opaque'}
    if observations:
        sections['goals'] = {'symbol': 'main.py:make_observations', 'projection': 'collection',
                             'target': {'entity': observations, 'path': '/data/observations', 'id_field': 'id'}}
    manifest = {'format_id': 'aps-project-code-2.0', 'entrypoint': 'main.py:main', 'sections': sections}
    if parameters:
        manifest['parameters'] = parameters
    if generator:
        manifest['generators'] = {generator: {'entrypoint': 'main.py', 'files': ['main.py'],
                                              'parameters': list(parameters or {})}}
        for alias, binding in bindings.items():
            binding['prepared'] = {'generator': generator, 'binding': alias}
    return manifest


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
