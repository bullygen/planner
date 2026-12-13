"""Declared contracts for public MSB operations and installed scenario steps.

These are trusted Python declarations, not experiment-specific data models or
another dispatcher. MSB owns execution; a contract describes and checks the
same boundary in an interactive caller and after restoration in a worker.
"""

import json
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import PurePath

from jsonschema import Draft202012Validator, SchemaError
from msb_arch import Serializable
from referencing import Registry

from planner.errors import PlannerError


def portable(value):
    """Project public MSB values into JSON without importing or executing a model."""
    if isinstance(value, Serializable):
        return value.to_dict()
    if isinstance(value, PurePath):
        return str(value)
    if isinstance(value, dict):
        if any(not isinstance(key, str) for key in value):
            raise PlannerError('OPERATION_DATA_INVALID', 'Ключи JSON должны быть строками')
        return {key: portable(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [portable(item) for item in value]
    if value is None or type(value) in (str, bool, int, float):
        return value
    raise PlannerError('OPERATION_DATA_INVALID', 'Нужны JSON-данные или публичная MSB-сущность')


def _finite_json(value):
    """Check finite portable values without building a second large JSON string."""
    result = portable(value)
    try:
        for _ in json.JSONEncoder(allow_nan=False).iterencode(result):
            pass
    except (TypeError, ValueError, OverflowError) as error:
        raise PlannerError('OPERATION_DATA_INVALID', 'Нужны конечные JSON-данные') from error
    return result


@lru_cache(maxsize=256)
def _check_declaration(serialized):
    """Reuse only the meta-schema check of an identical installed declaration."""
    Draft202012Validator.check_schema(json.loads(serialized))


def object_schema(properties=None, *, required=(), error_code=None):
    """An explicit closed parameter object; nested payload policies belong to providers."""
    return {'type': 'object', 'properties': deepcopy(properties or {}),
            'required': list(required), 'additionalProperties': False,
            **({'x-error-code': error_code} if error_code else {})}


def declared_defaults(fields):
    """Return the declared values at this level. The caller copies them before use."""
    return {key: rule['default'] for key, rule in fields.items() if isinstance(rule, dict) and 'default' in rule}


def _defaults(value, schema):
    """Apply only declared defaults; never invent missing units or measured values."""
    if value is None or type(value) in (str, bool, int, float):
        return value
    if isinstance(schema, dict):
        if isinstance(value, list) and isinstance(schema.get('items'), dict):
            return [_defaults(item, schema['items']) for item in value]
        if isinstance(value, dict) and (fields := schema.get('properties')):
            # One input may supply several fields with different defaults.
            result = value.copy() if type(value) is dict else deepcopy(value)
            for name, default in declared_defaults(fields).items():
                result.setdefault(name, default)
            for name, item in result.items():
                result[name] = _defaults(item, fields.get(name))
            return result
    return deepcopy(value)


def _validate(value, schema, code):
    """Validate without network schema resolution or disclosure of input values."""
    try:
        error = next(Draft202012Validator(schema, registry=Registry()).iter_errors(_finite_json(value)), None)
    except PlannerError:
        raise
    except Exception as error:
        raise PlannerError(code, 'Схема содержит неразрешимую ссылку') from error
    if error is not None:
        rule = schema
        for part in error.absolute_schema_path:
            if isinstance(rule, dict):
                code = rule.get('x-error-code', code)
            try:
                rule = rule[part]
            except (KeyError, IndexError, TypeError):
                break
        raise PlannerError(code, 'Данные не соответствуют объявленному контракту',
                           path=list(error.absolute_path), rule=error.validator)


@dataclass(frozen=True)
class OperationDescriptor:
    """One public action, including its routing, version and admission rules.

    input_types/result_types are trusted types, never import paths from JSON.
    parameter_variants may refine the parameter schema for different input
    types of the same MSB verb. Validators are cheap provider predicates with
    signature (subject, normalized_attributes, context); they do not run physics.
    result_validator receives (result, subject, normalized_attributes, context).
    """

    id: str
    provider_id: str
    provider_version: str
    role: str
    input_types: tuple[type, ...]
    result_types: tuple[type, ...]
    parameters_schema: dict = field(default_factory=object_schema)
    result_schema: dict = field(default_factory=dict)
    parameter_variants: dict[str, dict] = field(default_factory=dict)
    input_formats: tuple[str, ...] = ()
    input_format_variants: dict[str, tuple[str, ...]] = field(default_factory=dict)
    result_formats: tuple[str, ...] = ()
    publication_types: tuple[type, ...] = ()
    """Additional intermediate MSB results explicitly published by a composite action."""
    contract_version: str = '1.0'
    schema_id: str = ''
    operation: str = ''
    task: str | None = None
    side_effect_class: str = 'publish'
    execution_kind: str = 'worker'
    resource_requirements: dict = field(default_factory=dict)
    permissions: tuple[str, ...] = ()
    interfaces: tuple[str, ...] = ('python', 'cli', 'http')
    capabilities: dict = field(default_factory=dict)
    failure_codes: tuple[str, ...] = ()
    description: str = ''
    request_validator: Callable | None = field(default=None, repr=False, compare=False)
    result_validator: Callable | None = field(default=None, repr=False, compare=False)
    runtime_parameters: dict[str, Callable] = field(default_factory=dict, repr=False, compare=False)
    """Explicit Python-only arguments of infrastructure APIs, never transferable to a worker."""
    presentation: dict = field(default_factory=dict)
    """Explicit units/docs/port hints for generic clients; not a replacement for validation."""
    requirements_provider: Callable | None = field(default=None, repr=False, compare=False)
    """Determine additional execution requirements from the subject, attributes and context before running the action."""

    def __post_init__(self):
        """Reject incomplete declarations before publishing any operation to callers."""
        if (any(not isinstance(item, str) or not item.strip() for item in
                (self.id, self.provider_id, self.provider_version, self.role, self.contract_version))
                or self.execution_kind not in {'interactive', 'worker', 'trainer'}
                or self.side_effect_class not in {'read', 'publish', 'edit', 'external'}
                or any(not isinstance(types, tuple) or not types or
                       any(not isinstance(item, type) for item in types)
                       for types in (self.input_types, self.result_types))):
            raise PlannerError('OPERATION_DESCRIPTOR_INVALID', 'Нужен полный контракт операции')
        if self.task is not None and (not isinstance(self.task, str) or not self.task):
            raise PlannerError('OPERATION_DESCRIPTOR_INVALID', 'Нужно имя установленного шага')
        if (not isinstance(self.publication_types, tuple) or
                any(not isinstance(item, type) for item in self.publication_types)):
            raise PlannerError('OPERATION_DESCRIPTOR_INVALID', 'Нужны типы промежуточных результатов')
        if any(value is not None and not callable(value) for value in (self.request_validator, self.result_validator, self.requirements_provider)):
            raise PlannerError('OPERATION_DESCRIPTOR_INVALID', 'Проверки объявляются доверенными функциями')
        if (not isinstance(self.runtime_parameters, dict) or
                any(not isinstance(key, str) or not callable(value) for key, value in self.runtime_parameters.items())
                or self.runtime_parameters and self.execution_kind != 'interactive'):
            raise PlannerError('OPERATION_DESCRIPTOR_INVALID', 'Runtime-аргументы разрешены только интерактивным операциям')
        for name in ('input_formats', 'result_formats', 'permissions', 'interfaces', 'failure_codes'):
            values = getattr(self, name)
            if (not isinstance(values, tuple) or any(not isinstance(value, str) or not value for value in values)
                    or len(values) != len(set(values))):
                raise PlannerError('OPERATION_DESCRIPTOR_INVALID', 'Нужен кортеж уникальных имён', field=name)
        if set(self.interfaces) - {'python', 'cli', 'http'} or set(self.permissions) - {'read', 'write', 'admin'}:
            raise PlannerError('OPERATION_DESCRIPTOR_INVALID', 'Неизвестный интерфейс или право операции')
        if (not isinstance(self.parameter_variants, dict) or
                set(self.parameter_variants) - {item.__name__ for item in self.input_types}):
            raise PlannerError('OPERATION_DESCRIPTOR_INVALID', 'Варианты должны относиться к типам входа')
        if (not isinstance(self.input_format_variants, dict) or
                set(self.input_format_variants) - {item.__name__ for item in self.input_types} or
                any(not isinstance(values, tuple) or any(not isinstance(value, str) or not value for value in values)
                    for values in self.input_format_variants.values())):
            raise PlannerError('OPERATION_DESCRIPTOR_INVALID', 'Форматы должны относиться к типам входа')
        object.__setattr__(self, 'input_format_variants', deepcopy(self.input_format_variants))
        for schema in (self.parameters_schema, *self.parameter_variants.values()):
            if (not isinstance(schema, dict) or schema.get('type') != 'object'
                    or schema.get('additionalProperties') is not False):
                raise PlannerError('OPERATION_DESCRIPTOR_INVALID', 'Управляющие поля требуют закрытой object schema')
        for name in ('parameters_schema', 'result_schema', 'parameter_variants',
                     'resource_requirements', 'capabilities', 'presentation'):
            value = _finite_json(getattr(self, name))
            if not isinstance(value, dict):
                raise PlannerError('OPERATION_DESCRIPTOR_INVALID', 'Нужен JSON-объект', field=name)
            object.__setattr__(self, name, value)
        allowed = {'title', 'group', 'level', 'docs_ref', 'tutorial_refs', 'input_port', 'output_port', 'render_hints'}
        hints = self.presentation.get('render_hints', [])
        if (set(self.presentation) - allowed or not isinstance(hints, list)
                or any(not isinstance(item, str) or item not in {
                    'json', 'table', 'series', 'map', 'orbit', 'constraint_graph'} for item in hints)):
            raise PlannerError('OPERATION_DESCRIPTOR_INVALID', 'Неизвестные подсказки представления')
        for port in ('input_port', 'output_port'):
            value = self.presentation.get(port, {})
            if not isinstance(value, dict) or set(value) - {'unit', 'frame', 'time_scale', 'cardinality', 'optional', 'description'}:
                raise PlannerError('OPERATION_DESCRIPTOR_INVALID', 'Подсказка порта не может менять типы или форматы контракта')
        try:
            for schema in (self.parameters_schema, self.result_schema, *self.parameter_variants.values()):
                _check_declaration(json.dumps(schema, allow_nan=False))
        except SchemaError as error:
            raise PlannerError('OPERATION_DESCRIPTOR_INVALID', 'Некорректная JSON Schema') from error
        object.__setattr__(self, 'operation', self.operation or ('run_task' if self.task is not None else self.id))
        if self.task is not None and self.operation != 'run_task':
            raise PlannerError('OPERATION_DESCRIPTOR_INVALID', 'Сценарный шаг использует маршрут run_task')
        object.__setattr__(self, 'schema_id', self.schema_id or f'{self.provider_id}/{self.id}/{self.contract_version}')

    def parameters_for(self, subject):
        """Select declared overload metadata with the same inheritance order as Python."""
        return deepcopy(next((self.parameter_variants[base.__name__] for base in type(subject).__mro__
                              if base.__name__ in self.parameter_variants), self.parameters_schema))

    def validate_literals(self, attributes, *, deferred=()):
        """Check saved graph parameters whose upstream values do not yet exist.

        Deferred names are present in the graph, so their values alone are
        postponed. The ordinary request boundary validates the resolved values
        and selects the exact input overload before dispatch.
        """
        errors = []
        deferred = set(deferred)
        for schema in (self.parameters_schema, *self.parameter_variants.values()):
            fields = schema.get('properties', {})
            if pending := deferred.intersection(fields):
                schema = {**schema, 'properties': fields | {key: {} for key in pending}}
            try:
                _validate(_defaults(attributes, schema), schema,
                          schema.get('x-error-code', '0797_OPERATION_PARAMETERS_INVALID'))
            except PlannerError as error:
                errors.append(error)
            else:
                return
        raise errors[0]

    def validate_request(self, subject, attributes, *, context=None, contract_version=None):
        """Normalize and check before dispatch and again after worker restoration."""
        if contract_version is not None and contract_version != self.contract_version:
            raise PlannerError('OPERATION_VERSION_UNSUPPORTED', 'Несовместимая версия операции', operation=self.id)
        if not isinstance(subject, self.input_types):
            raise PlannerError('OPERATION_INPUT_UNSUPPORTED', 'Операция не поддерживает этот тип входа', operation=self.id)
        formats = next((self.input_format_variants[base.__name__] for base in type(subject).__mro__
                        if base.__name__ in self.input_format_variants), self.input_formats)
        if formats and getattr(subject, 'format_id', None) not in formats:
            raise PlannerError('OPERATION_INPUT_UNSUPPORTED', 'Операция не поддерживает этот формат', operation=self.id)
        if not isinstance(attributes, dict):
            raise PlannerError('OPERATION_PARAMETERS_INVALID', 'Параметры должны быть JSON-объектом')
        schema = self.parameters_for(subject)
        normalized = _defaults(attributes, schema)
        checked = dict(normalized)
        for name, accepts in self.runtime_parameters.items():
            if name in checked and accepts(checked[name]):
                checked[name] = None
                schema['properties'][name] = {}
        _validate(checked, schema, schema.get('x-error-code', '0797_OPERATION_PARAMETERS_INVALID'))
        if self.request_validator is not None:
            self.request_validator(subject, normalized, context)
        return normalized

    def validate_result_type(self, result):
        """The logical and stored representations retain the same public type and format."""
        if not isinstance(result, self.result_types):
            raise PlannerError('OPERATION_RESULT_INVALID', 'Неверный тип результата', operation=self.id)
        if self.result_formats and getattr(result, 'format_id', None) not in self.result_formats:
            raise PlannerError('OPERATION_RESULT_INVALID', 'Неверный формат результата', operation=self.id)

    def execution_requirements(self, subject, attributes, *, context=None):
        """Freeze declared requirements at admission and verify them again in the executor."""
        fixed = deepcopy(self.resource_requirements)
        if self.requirements_provider is not None:
            dynamic = _finite_json(self.requirements_provider(subject, attributes, context))
            if not isinstance(dynamic, dict) or any(key in fixed and fixed[key] != value for key, value in dynamic.items()):
                raise PlannerError('OPERATION_REQUIREMENTS_INVALID', 'Динамические требования не могут ослаблять фиксированный контракт')
            fixed.update(dynamic)
        return fixed

    def validate_result(self, result, subject, attributes, *, context=None):
        """Check provider output before publication, without claiming physical validity."""
        self.validate_result_type(result)
        _validate(result, self.result_schema, '0801_OPERATION_RESULT_INVALID')
        if self.result_validator is not None:
            self.result_validator(result, subject, attributes, context)
        return result

    def validate_publication(self, result, subject, attributes, *, context=None):
        """A composite step may publish declared intermediates, but cannot change its final output type."""
        if isinstance(result, self.result_types):
            return self.validate_result(result, subject, attributes, context=context)
        if not self.publication_types or not isinstance(result, self.publication_types):
            raise PlannerError('OPERATION_RESULT_INVALID', 'Необъявленный тип сохраняемого результата', operation=self.id)
        _finite_json(result)
        return result

    def describe(self):
        """One portable catalogue entry; callable implementations never enter project JSON."""
        return deepcopy({name: getattr(self, name) for name in (
            'id', 'provider_id', 'provider_version', 'role', 'parameters_schema', 'result_schema',
            'parameter_variants', 'input_formats', 'input_format_variants', 'result_formats', 'contract_version', 'schema_id',
            'operation', 'task', 'side_effect_class', 'execution_kind', 'resource_requirements',
            'permissions', 'interfaces', 'capabilities', 'failure_codes', 'description')} | {
                'input_types': [item.__name__ for item in self.input_types],
                'result_types': [item.__name__ for item in self.result_types],
                'publication_types': [item.__name__ for item in self.publication_types],
                'provider_validation': self.request_validator is not None,
                'runtime_parameters': list(self.runtime_parameters),
                'provider_result_validation': self.result_validator is not None,
                **({'presentation': self.presentation} if self.presentation else {}),
                **({'dynamic_resource_requirements': True} if self.requirements_provider is not None else {})})
