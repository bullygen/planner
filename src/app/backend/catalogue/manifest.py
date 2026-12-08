"""Export contracts inside their installed environment; consume them as JSON.

No importer is invoked while validating a saved manifest. Entity schemas are
presentation metadata; MSB invariants and provider predicates remain runtime
checks. Unknown units/time/frame are explicit None, never inferred from names.
"""

import enum
import inspect
import re
import types
import typing
from copy import deepcopy

from msb_arch import NonEmpty, NonNegative, NonZero, NotNone, Positive, Range

from planner.errors import PlannerError
from planner.storage.local_project_store import digest, json_bytes

FORMAT = 'aps-environment-1.0'
IMAGE = re.compile(r'[A-Za-z0-9][A-Za-z0-9._:/-]*@sha256:[a-f0-9]{64}')
FIELDS = {'format_id', 'catalogue', 'catalog_digest', 'engine_digest', 'software', 'executor',
          'image_ref', 'scientific_readiness', 'delivery', 'digest'}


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
                    import json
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
    from planner.domain.configuration_help import configuration_help
    help_entries = configuration_help(planner.registry.application_plugins())
    # Canonical JSON removes Python tuples without changing the wire contract.
    import json
    return json.loads(json_bytes({'operations': operations, 'types': type_rows, 'providers': providers,
                                  'engines': engines, 'field_help': help_entries}))


def export_environment(*, planner=None, image_ref=None, allow_checkout=False, include_project_inputs=False):
    from importlib import metadata
    from pathlib import Path

    import aps_app
    import planner as core
    from aps_app.jobs.environment import environment_digest, executor_manifest
    from planner import MissionPlanner
    from planner.domain import MissionProject
    from planner.runtime.provenance import software_manifest
    own = planner is None
    planner = planner or MissionPlanner(MissionProject(name='environment-catalogue'))
    try:
        installed = True
        for name, module, filename in (('asc-mission-planner', core, 'planner/__init__.py'),
                                       ('aps-app', aps_app, 'aps_app/__init__.py')):
            try:
                installed &= Path(module.__file__).resolve() == Path(metadata.distribution(name).locate_file(filename)).resolve()
            except metadata.PackageNotFoundError:
                installed = False
        if not installed and (not allow_checkout or image_ref is not None):
            raise PlannerError('ENVIRONMENT_NOT_INSTALLED', 'Экспортируйте manifest из установленных wheel; checkout разрешается явно только для разработки')
        catalogue = catalogue_manifest(planner)
        software, executor = software_manifest(planner=planner,include_project_inputs=include_project_inputs), executor_manifest()
        result = {'format_id': FORMAT, 'catalogue': catalogue, 'catalog_digest': digest(catalogue),
            'software': software, 'executor': executor, 'engine_digest': environment_digest(software, executor),
            'image_ref': image_ref, 'scientific_readiness': 'not_validated', 'delivery': 'installed' if installed else 'checkout'}
        result['digest'] = digest(result)
        return validate_environment(result)
    finally:
        if own:
            planner.close()


def validate_environment(value):
    """Check identities and structure, without loading modules named by the manifest."""
    try:
        return _validate_environment(value)
    except PlannerError:
        raise
    except (KeyError, TypeError, AttributeError, ValueError) as error:
        raise PlannerError('ENVIRONMENT_MANIFEST_INVALID', 'Некорректная структура manifest') from error


def _validate_environment(value):
    if not isinstance(value, dict) or set(value) != FIELDS or value.get('format_id') != FORMAT:
        raise PlannerError('ENVIRONMENT_MANIFEST_INVALID', 'Нужен manifest окружения известной версии')
    if value['image_ref'] is not None and (not isinstance(value['image_ref'], str) or not IMAGE.fullmatch(value['image_ref'])):
        raise PlannerError('ENVIRONMENT_IMAGE_INVALID', 'Нужен образ, закреплённый OCI digest')
    if value['image_ref'] is not None and value['delivery'] != 'installed':
        raise PlannerError('ENVIRONMENT_IMAGE_INVALID', 'Образ должен содержать установленные пакеты')
    if value['scientific_readiness'] != 'not_validated' or value['delivery'] not in {'installed', 'checkout'}:
        raise PlannerError('ENVIRONMENT_MANIFEST_INVALID', 'Manifest не подтверждает научную приёмку')
    from aps_app.jobs.environment import environment_digest
    if (digest({key: item for key, item in value.items() if key != 'digest'}) != value['digest']
            or digest(value['catalogue']) != value['catalog_digest']
            or environment_digest(value['software'], value['executor']) != value['engine_digest']):
        raise PlannerError('ENVIRONMENT_MANIFEST_CHANGED', 'Не совпали hashes manifest')
    catalogue = value['catalogue']
    if not isinstance(catalogue, dict) or set(catalogue) != {'operations', 'types', 'providers', 'engines', 'field_help'}:
        raise PlannerError('ENVIRONMENT_MANIFEST_INVALID', 'Некорректный каталог')
    if any(not isinstance(catalogue[key], dict) for key in ('operations', 'types', 'providers')):
        raise PlannerError('ENVIRONMENT_MANIFEST_INVALID', 'Нужны именованные записи каталога')
    routes = set()
    for identifier, entry in catalogue['operations'].items():
        if not isinstance(entry, dict) or not isinstance(entry.get('contract'), dict):
            raise PlannerError('ENVIRONMENT_MANIFEST_INVALID', 'Нужна запись контракта операции')
        contract = entry['contract']
        if not {'operation', 'task', 'id', 'input_types', 'result_types'} <= set(contract) or not isinstance(contract['operation'], str):
            raise PlannerError('ENVIRONMENT_MANIFEST_INVALID', 'Неполный контракт операции')
        if contract['task'] is not None and not isinstance(contract['task'], str):
            raise PlannerError('ENVIRONMENT_MANIFEST_INVALID', 'Некорректный task ID')
        route = (contract['operation'], contract['task'])
        if identifier != contract['id'] or digest(contract) != entry.get('contract_digest') or route in routes:
            raise PlannerError('ENVIRONMENT_MANIFEST_INVALID', 'Повреждён или повторён контракт операции')
        routes.add(route)
        if any(name not in catalogue['types'] for name in (*contract['input_types'], *contract['result_types'])):
            raise PlannerError('ENVIRONMENT_MANIFEST_INVALID', 'Не описан публичный тип операции')
    json_bytes(value)
    return deepcopy(value)


def verify_environment(planner, fixed):
    """Called in the selected runtime before numerical execution."""
    expected = validate_environment(fixed)
    current = export_environment(planner=planner, image_ref=expected['image_ref'], allow_checkout=expected['delivery'] == 'checkout',
                                 include_project_inputs=expected['software'].get('input_scope')!='runtime')
    if current['digest'] != expected['digest']:
        raise PlannerError('ENVIRONMENT_MISMATCH', 'Код, зависимости или каталог выбранного окружения изменились')
    return current
