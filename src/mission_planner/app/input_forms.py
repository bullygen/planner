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
                    or set(source) - {'path', 'value', 'label'} or not isinstance(source.get('path'), list)
                    or not source['path'] or any(not isinstance(key, str) or not key for key in source['path'])
                    or not isinstance(source.get('value'), str) or not source['value']
                    or ('label' in source and (not isinstance(source['label'], str) or not source['label']))):
                raise ValueError('Неверное описание ссылочного поля')
        if 'x-unique-key' in rule and (rule.get('type') != 'array'
                or not isinstance(rule['x-unique-key'], str) or not rule['x-unique-key']):
            raise ValueError('Неверное описание идентификаторов коллекции')
        for key in ('x-key-title', 'x-key-prefix'):
            if key in rule and (rule.get('type') != 'object' or not isinstance(rule[key], str) or not rule[key].strip()):
                raise ValueError('Неверное название ключа коллекции')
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
    annotations(schema)


def validate_declaration(form):
    """Проверить JSON и автономную схему; внешние ссылки не разрешаются."""
    if (not isinstance(form, InputForm) or not isinstance(form.title, str) or not form.title.strip()
            or not isinstance(form.schema, dict) or form.schema.get('type') != 'object'
            or not isinstance(form.draft, dict) or any(method is not None and not callable(method)
                                                       for method in (form.validate, form.prepare))):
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
                   'exclusiveMinimum': 'значение должно быть больше нижней границы'}
        reason = reasons.get(error.validator, 'значение не соответствует описанию поля')
        raise PlannerError('INPUT_FORM_VALUE_INVALID', f'{title}: {reason}.', field=path)
    _validate_relations(available[name].schema, entity, entity)
    if domain and available[name].validate is not None:
        available[name].validate(deepcopy(entity))


def prepare_input(plugins, name, entity):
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
    return result


def _validate_relations(rule, value, root, path=()):
    """Проверить ссылки на явно объявленные объекты того же входа.

    Это проверка идентичности, не расчёт радиовидимости, монтажа или общей
    динамики. Предметные связи и их физический смысл остаются у моделей.
    """
    if not isinstance(rule, dict):
        return
    title = rule.get('title') or (str(path[-1]) if path else 'Вход')
    source = rule.get('x-options-from')
    if source:
        collection = root
        for key in source['path']:
            collection = collection.get(key) if isinstance(collection, dict) else None
        available = [row[source['value']] for row in collection
                     if isinstance(row, dict) and isinstance(row.get(source['value']), str)] if isinstance(collection, list) else []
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
