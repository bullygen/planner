"""Discover the installed operations, editable inputs, and their public metadata."""

import enum
import inspect
import json
import types
import typing

from msb_arch import NonEmpty, NonNegative, NonZero, NotNone, Positive, Range

from planner.domain.content import digest, json_bytes
from planner.errors import PlannerError


def configurable_types():
    """MSB types that an author can create through MissionPlanner.configure."""
    from planner.domain import (ConstraintSpec, DataProduct, ExperimentIntent, PipelineDefinition,
                                PlanNode, RoutineDefinition, ScenarioGeneratorConfig, ScheduleCandidate)
    return {cls.__name__: cls for cls in (ExperimentIntent, ConstraintSpec, RoutineDefinition, PlanNode,
                                          PipelineDefinition, ScenarioGeneratorConfig, DataProduct, ScheduleCandidate)}


def standard_operations():
    """Common operation contracts, including the execution kind for stored jobs."""
    from planner.operations.contracts import planning_contracts
    from planner.plugins.training.core.contracts import operation_contracts
    return (*planning_contracts(), *operation_contracts())


def installed_operations(*, plugins=None):
    """Discover available tasks and operation contracts without running a model."""
    from planner import MissionPlanner
    from planner.runtime.operation_catalogue import assemble_operations
    from planner.runtime.registry import EngineRegistry
    registry = EngineRegistry(plugins=plugins)
    _, catalogue = assemble_operations(registry.application_plugins(), MissionPlanner.operation_implementations())
    return registry, catalogue


def _schema(annotation):
    origin, args = typing.get_origin(annotation), typing.get_args(annotation)
    if origin is typing.Annotated:
        value = _schema(args[0])
        for constraint in args[1:]:
            if isinstance(constraint, NotNone):
                if 'anyOf' in value:
                    choices = [item for item in value['anyOf'] if item != {'type': 'null'}]
                    value = {**value, 'anyOf': choices} if choices else {'not': {}}
                elif not value or value.get('type') == 'null':
                    value.setdefault('allOf', []).append({'not': {'type': 'null'}})
            elif isinstance(constraint, Positive):
                value['exclusiveMinimum'] = 0
            elif isinstance(constraint, NonNegative):
                value['minimum'] = 0
            elif isinstance(constraint, NonZero):
                value['not'] = {'const': 0}
            elif isinstance(constraint, NonEmpty):
                value.update(minLength=1, pattern=r'\S')
            elif isinstance(constraint, Range):
                value.update(minimum=constraint.minimum, maximum=constraint.maximum)
        return value
    if origin in (typing.Union, types.UnionType):
        return {'anyOf': [_schema(item) for item in args]}
    if origin is typing.Literal:
        return {'enum': list(args)}
    if origin in (list, tuple, set) or annotation in (list, tuple, set):
        if origin is tuple and args and args[-1] is not Ellipsis:
            return {'type': 'array', 'items': [_schema(item) for item in args], 'minItems': len(args), 'maxItems': len(args)}
        return {'type': 'array', 'items': _schema(args[0]) if args else {}}
    if origin is dict or annotation is dict:
        return {'type': 'object', **({'additionalProperties': _schema(args[1])} if len(args) > 1 else {})}
    if annotation in (str, int, float, bool, type(None)):
        return {'type': {str: 'string', int: 'integer', float: 'number', bool: 'boolean', type(None): 'null'}[annotation]}
    if isinstance(annotation, type) and issubclass(annotation, enum.Enum):
        return {'enum': [member.value for member in annotation]}
    if isinstance(annotation, type) and callable(getattr(annotation, 'to_dict', None)):
        return {'$ref': '#/$defs/' + annotation.__name__.replace('~', '~0').replace('/', '~1')}
    return {}


def catalogue_manifest(planner):
    """Introspect only declared types/operations; importing a random class cannot publish it."""
    from planner.domain import DOMAIN_TYPES
    contracts = planner.operation_catalogue.describe()
    declared = set(DOMAIN_TYPES)
    for row in contracts.values():
        descriptor = planner.operation_catalogue.descriptor(row['id'])
        declared.update((*descriptor.input_types, *descriptor.result_types, *descriptor.publication_types))
    pending = list(declared)
    while pending:
        cls = pending.pop()
        if not isinstance(cls, type):
            continue
        for annotation in typing.get_type_hints(cls).values():
            stack = [annotation]
            while stack:
                item = stack.pop()
                if isinstance(item, type) and callable(getattr(item, 'to_dict', None)) and item not in declared:
                    declared.add(item)
                    pending.append(item)
                stack.extend(typing.get_args(item))
    public = planner.get_catalogue()
    configurable = set(public['configuration_types'])
    type_rows = {}
    for cls in sorted(declared, key=lambda item: (item.__name__, item.__module__)):
        if cls.__name__ in type_rows and type_rows[cls.__name__]['module'] != cls.__module__:
            raise PlannerError('CATALOGUE_TYPE_CONFLICT', 'Два публичных типа имеют одинаковый MSB ID', type_id=cls.__name__)
        hints = typing.get_type_hints(cls, include_extras=True)
        properties = {name: _schema(annotation) for name, annotation in hints.items() if not name.startswith('_')}
        required, defaults = [], {}
        for name, annotation in hints.items():
            if name.startswith('_'):
                continue
            default = inspect.getattr_static(cls, name, None)
            if default is not None:
                try:
                    defaults[name] = json.loads(json_bytes(default))
                except (TypeError, ValueError):
                    pass
            if typing.get_origin(annotation) is typing.Annotated and any(
                    isinstance(constraint, NotNone) for constraint in typing.get_args(annotation)[1:]) and default is None:
                required.append(name)
        entity = callable(getattr(cls, 'to_dict', None))
        if entity:
            properties['type'] = {'type': 'string', 'const': cls.__name__}
        schema = ({'type': 'object', 'properties': properties, 'required': sorted(required)} if entity else _schema(cls))
        type_rows[cls.__name__] = {'id': cls.__name__, 'module': cls.__module__,
            'lineage': [base.__name__ for base in cls.__mro__], 'description': cls.__doc__ or '',
            'presentation_schema': schema, 'defaults': defaults,
            'configurable': cls.__name__ in configurable,
            'field_descriptions': public.get('field_descriptions', {}).get(cls.__name__, {}),
            'validation': 'MSB/provider', 'units': None, 'frame': None, 'time_scale': None}
    providers = {plugin.name: {'version': plugin.version, 'requires_core': plugin.requires_core,
        'status': plugin.availability.get('status', 'installed')}
        for plugin in planner.registry.application_plugins()}
    operations = {}
    for identifier, contract in contracts.items():
        hints = contract.get('presentation', {})
        operations[identifier] = {'operation_id': contract['provider_id'] + '/' + identifier,
            'contract': contract, 'contract_digest': digest(contract),
            'title': hints.get('title', identifier), 'group': hints.get('group'), 'level': hints.get('level'),
            'availability': providers.get(contract['provider_id'], {}).get('status', 'installed'),
            'input_port': {'types': contract['input_types'], 'cardinality': 'one', 'formats': contract['input_formats'],
                           'format_variants': contract.get('input_format_variants', {}),
                           'unit': None, 'frame': None, 'time_scale': None, **hints.get('input_port', {})},
            'output_port': {'types': contract['result_types'], 'cardinality': 'one', 'formats': contract['result_formats'],
                            'unit': None, 'frame': None, 'time_scale': None, **hints.get('output_port', {})},
            'docs_ref': hints.get('docs_ref'), 'tutorial_refs': hints.get('tutorial_refs', []),
            'render_hints': hints.get('render_hints', ['json'])}
    engines = [{key: row[key] for key in ('kind', 'plugin_id', 'plugin_version', 'implementation_digest',
                                         'contract_version', 'capabilities', 'scenarios')}
               for row in planner.registry.describe()]
    # Canonical JSON removes Python tuples without changing the wire contract.
    return json.loads(json_bytes({'operations': operations, 'types': type_rows, 'providers': providers,
                                  'engines': engines, 'field_help': public['configuration_help']}))
