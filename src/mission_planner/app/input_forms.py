"""Декларативные формы входов: только данные, без запуска научных моделей.

Форма описывает обычный сериализованный объект MSB. Черновик может быть
неполным; сохранение через configure проверяет заполненный документ.
"""
import json
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass
from functools import lru_cache

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

from mission_planner.errors import PlannerError


@dataclass(frozen=True)
class InputForm:
    """Схема полей и пустой черновик для общей формы Python/браузера.

    ``draft`` содержит структурные имена, выбор моделей и явно объявленные
    настройки. Неизвестные физические значения следует оставлять отсутствующими.
    ``schema`` описывает конечный вход, включая единицы через ``x-unit``.
    """

    title: str
    schema: dict
    draft: dict
    validate: Callable | None = None
    """Необязательная проверка предметных связей доверенным пакетом, без расчёта моделей."""
    prepare: Callable | None = None
    """Необязательное приведение служебных полей из явных входов, без подстановки физики."""
    validate_context: Callable | None = None
    """Проверка (entity, planner) относительно сохранённых входов и каталога, без вычисления моделей."""


@lru_cache(maxsize=128)
def _check_schema(serialized):
    """Повторный выбор движка не повторяет проверку неизменённой метасхемы."""
    schema = json.loads(serialized)
    def references(value):
        if isinstance(value, dict):
            return any(key in {'$ref', '$dynamicRef'} or references(item) for key, item in value.items())
        return isinstance(value, list) and any(references(item) for item in value)
    if references(schema):
        raise ValueError('Схема должна быть автономной')
    Draft202012Validator.check_schema(schema)
    def annotations(rule):
        if not isinstance(rule, dict):
            return
        if 'x-options-from' in rule:
            source = rule['x-options-from']
            if (rule.get('type') != 'string' or not isinstance(source, dict)
                    or set(source) - {'path', 'paths', 'value', 'label', 'where'}
                    or ('path' in source) == ('paths' in source)
                    or not isinstance(source.get('paths', [source.get('path')]), list)
                    or not source.get('paths', [source.get('path')])
                    or any(not isinstance(path, list) or not path or any(not isinstance(key, str) or not key for key in path)
                           for path in source.get('paths', [source.get('path')]))
                    or not isinstance(source.get('value'), str) or not source['value']
                    or ('label' in source and (not isinstance(source['label'], str) or not source['label']))):
                raise ValueError('Неверное описание ссылочного поля')
            if 'where' in source and (not isinstance(source['where'], dict)
                    or set(source['where']) != {'field', 'contains'}
                    or any(not isinstance(value, str) or not value for value in source['where'].values())):
                raise ValueError('Неверное условие отбора объектов')
        if 'x-unique-key' in rule and (rule.get('type') != 'array'
                or not isinstance(rule['x-unique-key'], str) or not rule['x-unique-key']):
            raise ValueError('Неверное описание идентификаторов коллекции')
        if 'x-project-types' in rule and (rule.get('type') != 'string'
                or not isinstance(rule['x-project-types'], list) or not rule['x-project-types']
                or any(not isinstance(name, str) or not name.strip() for name in rule['x-project-types'])
                or len(set(rule['x-project-types'])) != len(rule['x-project-types'])):
            raise ValueError('Нужны разные типы сохраняемых объектов для выбора ссылки')
        if 'x-engine-kind' in rule and (rule.get('type') != 'string'
                or rule['x-engine-kind'] not in ('outer','scheduler','twin','observation','science','training')):
            raise ValueError('Нужен известный тип вычислительного модуля')
        for key in ('x-key-title', 'x-key-prefix', 'x-key-separator'):
            if key in rule and (rule.get('type') != 'object' or not isinstance(rule[key], str) or not rule[key].strip()):
                raise ValueError('Неверное название ключа коллекции')
        if 'x-empty-label' in rule and (not isinstance(rule['x-empty-label'], str) or not rule['x-empty-label'].strip()):
            raise ValueError('Неверная подпись пустого выбора')
        if 'x-discriminator' in rule:
            key = rule['x-discriminator']
            cases = rule.get('oneOf')
            if (rule.get('type') != 'object' or not isinstance(key, str) or key not in rule.get('properties', {})
                    or not isinstance(cases, list) or not cases
                    or any(not isinstance(case, dict) or 'const' not in case.get('properties', {}).get(key, {}) for case in cases)):
                raise ValueError('Неверное описание вариантов формы')
        if 'x-module-settings' in rule:
            settings = rule['x-module-settings']
            if (rule.get('type') != 'object' or not isinstance(settings, dict)
                    or set(settings) != {'kind', 'scenario', 'engine', 'parameters', 'mode'}
                    or any(not isinstance(item, str) or not item for item in settings.values())
                    or any(settings[key] not in rule.get('properties', {}) for key in ('engine', 'parameters', 'mode'))):
                raise ValueError('Неверное описание настроек модуля')
        if 'x-parameter-path' in rule:
            spec = rule['x-parameter-path']
            if (rule.get('type') != 'array' or not isinstance(spec, dict)
                    or set(spec) != {'system_path', 'input_field', 'policy'}
                    or not isinstance(spec['system_path'], list) or not spec['system_path']
                    or any(not isinstance(key, str) or not key for key in spec['system_path'])
                    or not isinstance(spec['input_field'], str) or not spec['input_field']
                    or not isinstance(spec['policy'], dict)):
                raise ValueError('Неверное описание выбора численного поля')
        if 'x-state-choice' in rule:
            spec = rule['x-state-choice']
            if (rule.get('type') != 'string' or not isinstance(spec, dict)
                    or set(spec) - {'kind', 'owner_up', 'bindings_path', 'components_path', 'component_field', 'source_field', 'unit_field', 'unit_map'}
                    or spec.get('kind') not in ('component', 'source', 'field')
                    or type(spec.get('owner_up')) is not int or spec['owner_up'] < 1
                    or any(not isinstance(spec.get(key), list) or not spec[key]
                           or any(not isinstance(part, str) or not part for part in spec[key])
                           for key in ('bindings_path', 'components_path'))
                    or any(not isinstance(spec.get(key), str) or not spec[key]
                           for key in ('component_field', 'source_field'))
                    or 'unit_field' in spec and (not isinstance(spec['unit_field'], str) or not spec['unit_field'])
                    or 'unit_map' in spec and (not isinstance(spec['unit_map'], list) or not spec['unit_map']
                        or any(not isinstance(key, str) or not key for key in spec['unit_map']))):
                raise ValueError('Неверное описание выбора поля состояния')
        if 'x-project-input' in rule and (rule.get('type') != 'string' or rule['x-project-input'] is not True):
            raise ValueError('Неверное описание выбора входа проекта')
        for key in ('x-input-objects-from', 'x-input-adapters-from', 'x-input-adapter-from'):
            if key in rule and (rule.get('type') != 'string' or not isinstance(rule[key], str) or not rule[key]):
                raise ValueError('Неверное описание выбора объекта модели')
        for child in rule.get('properties', {}).values():
            annotations(child)
        for key in ('items', 'additionalProperties'):
            annotations(rule.get(key))
        for child in rule.get('prefixItems', []):
            annotations(child)
        for child in rule.get('oneOf', []):
            annotations(child)
    annotations(schema)


def validate_declaration(form):
    """Проверить JSON и автономную схему; внешние ссылки не разрешаются."""
    if (not isinstance(form, InputForm) or not isinstance(form.title, str) or not form.title.strip()
            or not isinstance(form.schema, dict) or form.schema.get('type') != 'object'
            or not isinstance(form.draft, dict) or any(method is not None and not callable(method)
                                                       for method in (form.validate, form.prepare, form.validate_context))):
        raise PlannerError('INPUT_FORM_INVALID', 'Нужны название, схема объекта и словарь черновика')
    try:
        json.dumps(form.draft, allow_nan=False)
        _check_schema(json.dumps(form.schema, allow_nan=False, sort_keys=True))
    except (TypeError, ValueError, SchemaError) as error:
        raise PlannerError('INPUT_FORM_INVALID', 'Нужна конечная JSON-схема без ссылок') from error


def forms(plugins):
    """Собрать уникальные формы доверенных пакетов без вызова их примеров."""
    result = {}
    for plugin in plugins:
        if not isinstance(plugin.input_forms, dict):
            raise PlannerError('INPUT_FORM_INVALID', 'Нужен словарь форм')
        for name, form in plugin.input_forms.items():
            if not isinstance(name, str) or not name.strip() or name in result:
                raise PlannerError('INPUT_FORM_INVALID', 'Имя формы должно быть непустым и уникальным')
            validate_declaration(form)
            result[name] = form
    return result


def describe_forms(plugins):
    """Публичное описание для построения полей; возвращаются независимые данные."""
    return {name: {'title': form.title, 'schema': deepcopy(form.schema), 'draft': deepcopy(form.draft)}
            for name, form in forms(plugins).items()}


def validate_input(plugins, name, entity, *, domain=True):
    """Проверить заполненный вход; вернуть ошибку с путём к полю без мутации."""
    available = forms(plugins)
    if not isinstance(name, str) or name not in available:
        raise PlannerError('INPUT_FORM_UNAVAILABLE', 'Форма входа не установлена')
    try:
        json.dumps(entity, allow_nan=False)
    except (TypeError, ValueError) as error:
        raise PlannerError('INPUT_FORM_VALUE_INVALID', 'Вход должен содержать конечные JSON-значения') from error
    error = next(Draft202012Validator(available[name].schema).iter_errors(entity), None)
    if error is not None:
        path = list(error.absolute_path)
        title = error.schema.get('title') or (str(path[-1]) if path else 'Вход')
        if error.validator == 'required':
            key = next(key for key in error.validator_value if key not in error.instance)
            title = error.schema.get('properties', {}).get(key, {}).get('title') or key
            path.append(key)
        reasons = {'required': 'заполните обязательное поле', 'type': 'проверьте тип значения',
                   'minLength': 'укажите непустое значение', 'minItems': 'добавьте необходимые элементы',
                   'minProperties': 'добавьте необходимые элементы', 'maxItems': 'слишком много элементов',
                   'uniqueItems': 'элементы не должны повторяться', 'enum': 'выберите допустимое значение',
                   'const': 'значение не соответствует выбранной форме',
                   'minimum': 'значение меньше допустимого', 'maximum': 'значение больше допустимого',
                   'exclusiveMinimum': 'значение должно быть больше нижней границы',
                   'exclusiveMaximum': 'значение должно быть меньше верхней границы'}
        reason = reasons.get(error.validator, 'значение не соответствует описанию поля')
        raise PlannerError('INPUT_FORM_VALUE_INVALID', f'{title}: {reason}.', field=path)
    _validate_relations(available[name].schema, entity, entity)
    if domain and available[name].validate is not None:
        available[name].validate(deepcopy(entity))


def prepare_input(plugins, name, entity, *, context=None):
    """Подготовить и проверить независимый вход той же операции configure.

    Сначала проверяется заполненная схема. Автор формы может вывести служебные
    количества или часы из введённых значений, сохранив имя и тип объекта.
    Физические значения по умолчанию не являются задачей этого преобразования.
    """
    validate_input(plugins, name, entity, domain=False)
    result = deepcopy(entity)
    form = forms(plugins)[name]
    if form.prepare is not None:
        result = form.prepare(result)
        if not isinstance(result, dict) or any(result.get(key) != entity.get(key) for key in ('name', 'type')):
            raise PlannerError('INPUT_FORM_PREPARATION_INVALID', 'Подготовка должна сохранить имя и тип входа')
    validate_input(plugins, name, result)
    if form.validate_context is not None:
        form.validate_context(deepcopy(result), context)
    return result


def _validate_relations(rule, value, root, path=()):
    """Проверить ссылки на явно объявленные объекты того же входа.

    Это проверка идентичности, не расчёт радиовидимости, монтажа или общей
    динамики. Предметные связи и их физический смысл остаются у моделей.
    """
    if not isinstance(rule, dict):
        return
    discriminator = rule.get('x-discriminator')
    if discriminator and isinstance(value, dict):
        selected = value.get(discriminator, rule.get('properties', {}).get(discriminator, {}).get('default'))
        branch = next((item for item in rule.get('oneOf', [])
                       if item.get('properties', {}).get(discriminator, {}).get('const') == selected), None)
        if branch:
            rule = {**rule, 'properties': {**rule.get('properties', {}), **branch.get('properties', {})}}
    title = rule.get('title') or (str(path[-1]) if path else 'Вход')
    source = rule.get('x-options-from')
    if source:
        available = []
        for keys in source.get('paths', [source.get('path')]):
            collection = root
            for key in keys:
                collection = collection.get(key) if isinstance(collection, dict) else None
            if isinstance(collection, list):
                available.extend(row[source['value']] for row in collection
                    if isinstance(row, dict) and isinstance(row.get(source['value']), str)
                    and ('where' not in source or isinstance(row.get(source['where']['field']), list)
                         and source['where']['contains'] in row[source['where']['field']]))
        if value not in available:
            raise PlannerError('INPUT_FORM_REFERENCE_INVALID', f'{title}: выберите существующий объект.', field=list(path))
    if isinstance(value, dict):
        for key, child in value.items():
            nested = rule.get('properties', {}).get(key, rule.get('additionalProperties'))
            _validate_relations(nested, child, root, (*path, key))
    elif isinstance(value, list):
        unique = rule.get('x-unique-key')
        if unique:
            seen = set()
            for index, row in enumerate(value):
                identity = row.get(unique) if isinstance(row, dict) else None
                if not isinstance(identity, str) or not identity.strip() or identity in seen:
                    raise PlannerError('INPUT_FORM_REFERENCE_INVALID',
                        f'{title}: нужны разные непустые идентификаторы.', field=[*path, index, unique])
                seen.add(identity)
        for index, child in enumerate(value):
            prefix = rule.get('prefixItems', [])
            _validate_relations(prefix[index] if index < len(prefix) else rule.get('items'), child, root, (*path, index))
