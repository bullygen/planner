"""Portable operation graphs; MSB alone orders, dispatches and resolves their edges."""

import json
from copy import deepcopy
from graphlib import CycleError, TopologicalSorter

from planner.domain import DataProduct, PipelineDefinition
from planner.domain.content import digest
from planner.errors import PlannerError
from planner.ports.operation import portable

__all__ = ['FORMAT', 'PIPELINE_OPERATIONS', 'arguments', 'pipeline_operation', 'request_operations', 'run_pipeline', 'validate_pipeline']

FORMAT = 'pipeline-run-1.0'
PIPELINE_OPERATIONS = frozenset({'run_pipeline', 'run_training_pipeline'})
STRUCTURE = {'operation', 'obj', 'after', 'attributes'}


def arguments(step):
    """Flatten the two public MSB spellings without interpreting domain data."""
    return step_arguments(step, STRUCTURE, 'PIPELINE_INVALID')


def step_arguments(step, structure, invalid):
    nested = step.get('attributes', {})
    if not isinstance(nested, dict):
        raise PlannerError(invalid, 'attributes должен быть объектом')
    return {**nested, **{key: value for key, value in step.items() if key not in structure}}


def references(value, known):
    """Read MSB edges for admission only; substitution belongs to MSB.pipeline."""
    if isinstance(value, str) and value.startswith('@') and not value.startswith('@@'):
        body = value[1:]
        return {body if body in known else body.partition('.')[0]}
    if isinstance(value, dict):
        return set().union(*(references(item, known) for item in value.values()))
    if isinstance(value, list):
        return set().union(*(references(item, known) for item in value))
    return set()


def step_dependencies(name, step, parameters, previous, known):
    """Use the same input names and references for admission and recalculation."""
    obj = step.get('obj', '@' + previous if previous is not None else None)
    if obj is not None and (not isinstance(obj, str) or not obj.startswith('@') or obj.startswith('@@')):
        raise PlannerError('PIPELINE_REFERENCE', 'obj — ссылка @шаг, @вход либо null для проекта', step=name)
    after = step.get('after', [])
    if isinstance(after, str):
        after = [after]
    if not isinstance(after, list) or any(not isinstance(key, str) for key in after):
        raise PlannerError('PIPELINE_REFERENCE', 'after должен перечислять имена шагов', step=name)
    links = {key: references(value, known) for key, value in parameters.items()}
    dependencies = references(obj, known).union(*links.values())
    dependencies.update(key.removeprefix('@') for key in after)
    return obj, dependencies, links


def check_cycles(graph, code, message):
    """Only MSB needs an execution order."""
    try:
        TopologicalSorter(graph).prepare()
    except CycleError as error:
        raise PlannerError(code, message) from error


def _step_contract(catalogue, name, step):
    if not isinstance(step, dict) or 'method' in step or 'name' in step:
        raise PlannerError('PIPELINE_INVALID', 'Шаг задаёт operation, obj, after и параметры', step=name)
    parameters = arguments(step)
    return parameters, catalogue.resolve(step.get('operation'), parameters)


def validate_pipeline(planner, definition, *, bindings=None, execution_kind='worker',
                      allowed_operations=None):
    """Check the complete graph before the first model or publication is invoked.

    Bindings are named project objects, not Python factories. Parameter values
    produced by previous steps meet their full operation contract after MSB
    resolves the reference. No domain, experiment or numerical preset is inferred.
    """
    if not isinstance(definition, PipelineDefinition) or not definition.steps:
        raise PlannerError('PIPELINE_INVALID', 'Нужна непустая PipelineDefinition')
    steps, bindings = definition.steps, bindings or {}
    try:
        json.dumps(portable(steps), allow_nan=False)
    except (TypeError, ValueError, OverflowError) as error:
        raise PlannerError('PIPELINE_INVALID', 'Шаги должны содержать конечные JSON-данные') from error
    if (not isinstance(steps, dict) or not isinstance(bindings, dict)
            or set(steps) & set(bindings)
            or any(not isinstance(key, str) or not key or key.startswith('@')
                   for key in (*steps, *bindings))):
        raise PlannerError('PIPELINE_INVALID', 'Нужны уникальные имена шагов и входов')
    known = set(steps) | set(bindings)
    inputs = {}
    for alias, item in bindings.items():
        if not isinstance(item, str) or not item:
            raise PlannerError('PIPELINE_INPUT', 'Вход должен называть объект проекта', input=alias)
        inputs[alias] = planner.project.get_item(item)
    graph = {name: set() for name in bindings}
    descriptors = {}
    previous = next(reversed(bindings), None)
    for name, step in steps.items():
        parameters, descriptor = _step_contract(planner.operation_catalogue, name, step)
        if (descriptor.operation in PIPELINE_OPERATIONS
                or descriptor.capabilities.get('standalone_job')
                or descriptor.side_effect_class in {'external', 'edit'}
                or 'http' not in descriptor.interfaces and descriptor.operation != 'inspect'
                or allowed_operations is not None and descriptor.operation not in allowed_operations):
            raise PlannerError('PIPELINE_OPERATION', 'Операция недоступна в сохраняемом графе', step=name)
        if descriptor.execution_kind == 'trainer' and execution_kind != 'trainer':
            raise PlannerError('PIPELINE_QUEUE', 'Граф содержит обучение: нужна очередь trainer', step=name)
        obj, graph[name], links = step_dependencies(name, step, parameters, previous, known)
        if not graph[name] <= known:
            raise PlannerError('PIPELINE_REFERENCE', 'Ссылка указывает на отсутствующий шаг', step=name)
        literals = {key: value for key, value in parameters.items()
                    if key != 'compute_budget' and not (descriptor.task is not None and key == 'task')}
        deferred = {key for key in literals if links[key]}
        descriptor.validate_literals(literals, deferred=deferred)
        if 'compute_budget' in parameters:
            from planner.runtime.compute_budget import validate_limits
            validate_limits(parameters['compute_budget'])
        if not deferred and (obj is None or obj[1:] in inputs):
            planner.validate_request(descriptor.operation, inputs.get(obj[1:]) if obj else None, parameters)
        descriptors[name] = descriptor
        previous = name
    check_cycles(graph, 'PIPELINE_CYCLE', 'Граф содержит цикл зависимостей')
    return descriptors


def pipeline_operation(catalogue, steps):
    """Select the existing queue operation from the installed contracts of the steps."""
    if not isinstance(steps, dict) or not steps:
        raise PlannerError('PIPELINE_INVALID', 'Нужны шаги программы')
    for name, step in steps.items():
        _, descriptor = _step_contract(catalogue, name, step)
        if descriptor.execution_kind == 'trainer':
            return 'run_training_pipeline'
    return 'run_pipeline'


def request_operations(planner, operation, subject, attributes):
    """Resolve one request and its saved graph steps. Accept a project name or a live graph."""
    descriptor = planner.operation_catalogue.resolve(operation, attributes)
    if operation not in PIPELINE_OPERATIONS:
        return (descriptor,)
    if isinstance(subject, str):
        subject = planner.project.get_item(subject)
    steps = validate_pipeline(planner, planner.materialize(subject),
                              bindings=attributes.get('bindings'), execution_kind=descriptor.execution_kind)
    return (descriptor, *steps.values())


def run_pipeline(planner, definition, *, bindings=None, execution_kind='worker'):
    """Run the existing MSB graph and retain successful, failed and skipped steps."""
    from planner.runtime.runs.results import keep_result, matching_fingerprint

    bindings = deepcopy(bindings or {})
    validate_pipeline(planner, definition, bindings=bindings, execution_kind=execution_kind)
    inputs = {alias: {'name': name, 'fingerprint': planner.project.get_item(name).fingerprint()}
              for alias, name in bindings.items()}
    steps = {alias: {'operation': 'inspect', 'obj': None, 'get_item': {'name': name}}
             for alias, name in bindings.items()}
    steps.update(deepcopy(definition.steps))
    run = planner.pipeline(steps, raise_on_error=False)
    records = {}
    for name in definition.steps:
        response = run[name]
        row = {'status': 'COMPLETE' if response.get('status') else
               'SKIPPED' if response.get('skipped') else 'FAILED'}
        if response.get('status'):
            output = run.of(name)
            if callable(getattr(output, 'to_dict', None)):
                fingerprint = matching_fingerprint(planner.project, output)
                row['output'] = ({'name': output.name, 'type': type(output).__name__,
                                  'fingerprint': fingerprint} if fingerprint is not None else
                                 {'value': output.to_dict()})
            else:
                row['output'] = {'value': portable(output)}
        else:
            row.update(error=response.get('error'), error_type=response.get('error_type'))
        records[name] = row
    snapshot = definition.to_dict()
    return keep_result(planner, DataProduct(name='pipeline-run', format_id=FORMAT,
        data={'status': 'FAILED' if run.failed else 'COMPLETE', 'steps': records},
        provenance={'definition': snapshot, 'definition_hash': digest(snapshot),
                    'inputs': inputs}), namespace='pipeline')
