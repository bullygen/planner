"""Общие поля постановки наблюдений для предметных форм ввода."""
from planner.runtime.catalogue.input_forms import InputForm


def vector_fields(title, labels, units):
    """Компоненты фиксированного вектора видны сразу; единицы могут различаться."""
    if isinstance(units, str):
        units = [units] * len(labels)
    return {'type': 'array', 'title': title, 'minItems': len(labels), 'maxItems': len(labels),
            'prefixItems': [number(label, unit) for label, unit in zip(labels, units, strict=True)], 'items': False}


def physical_input_form(*, title, scenario, frame, config_schema, twin, validate=None, prepare=None):
    """Физический вход для общей программы; наблюдения задаются в составе опыта."""
    from dataclasses import replace
    form = intent_form(title=title, scenario=scenario, frame=frame, config_schema=config_schema,
                       twin=twin, goal_kinds=('point',))
    form.schema['description'] = 'Здесь задаются физические условия и оборудование. Программу наблюдений и передач задайте в составе эксперимента.'
    form.schema['properties']['scenario']['properties']['sandbox'] = {
        'type': 'boolean', 'title': 'Проектный или учебный режим проверки',
        'description': 'Допускает короткие контрольные наблюдения и предварительные измерения. Не означает аппаратный допуск.',
    }
    form.schema['properties']['goals'] = {'type': 'object', 'x-hidden': True, 'required': ['items'],
        'properties': {'name': {'type': 'string', 'default': 'goals', 'x-hidden': True},
                       'items': {'type': 'object', 'maxProperties': 0}}}
    return replace(form, validate=validate, prepare=prepare)


def number(title, unit=None, **bounds):
    """Конечный числовой ввод с единицей, без физического значения по умолчанию."""
    return {'type': 'number', 'title': title, **({'x-unit': unit} if unit else {}), **bounds}


def object_fields(title, properties, required=()):
    """Группа полей; дополнительные поля сохраняются для расширенных входов."""
    return {'type': 'object', 'title': title, 'properties': properties, 'required': list(required)}


def intent_form(*, title, scenario, frame, config_schema, twin, goal_kinds,
                source_options=None, resource_options=None):
    """Описать обычный ExperimentIntent без копирования учебной фабрики.

    Редактор пишет прямо сериализованный MSB-объект. ``x-key-name`` связывает
    имя элемента Goals с ключом коллекции; окна имеют структурное имя.
    Физические каталоги и эпоха отсутствуют до явного ввода пользователя.
    """
    label = {'type': 'string', 'minLength': 1, 'title': 'Имя'}
    window = object_fields('Окно наблюдения', {
        'name': {'const': 'window', 'default': 'window', 'x-hidden': True},
        'start_s': number('Начало окна', 's', minimum=0),
        'end_s': number('Конец окна', 's', exclusiveMinimum=0),
    }, ('start_s', 'end_s'))
    goal = object_fields('Наблюдение', {
        'name': {**label, 'x-hidden': True},
        'target_id': {'type': 'string', 'title': 'Источник', 'minLength': 1},
        'kind': {'type': 'string', 'title': 'Действие', 'enum': list(goal_kinds), 'default': goal_kinds[0]},
        'duration_s': number('Длительность', 's', exclusiveMinimum=0),
        'windows': {'type': 'array', 'title': 'Разрешённые окна', 'items': window, 'minItems': 1},
        'resources': {'type': 'array', 'title': 'Ресурсы', 'items': {'type': 'string', 'minLength': 1},
                      'minItems': 1, 'uniqueItems': True},
        'priority': number('Приоритет', minimum=0, default=1),
        'optional': {'type': 'boolean', 'title': 'Можно пропустить', 'default': False},
    }, ('name', 'target_id', 'kind', 'duration_s', 'windows', 'resources'))
    if source_options is not None:
        goal['properties']['target_id']['x-options-from'] = source_options
    if resource_options is not None:
        goal['properties']['resources']['items']['x-options-from'] = resource_options
    scene = object_fields('Условия опыта', {
        'name': {'type': 'string', 'default': 'conditions', 'x-hidden': True},
        'epoch_utc': {'type': 'string', 'title': 'Начало сеанса, UTC', 'minLength': 1,
                      'description': 'Полная эпоха ISO: год-месяц-деньTчасы:минуты:секундыZ.'},
        'horizon_s': number('Горизонт', 's', exclusiveMinimum=0),
        'time_quantum_s': number('Шаг расписания', 's', exclusiveMinimum=0),
        'frame': {'const': frame, 'x-hidden': True},
        'scenario': {'const': scenario, 'x-hidden': True},
        'config': config_schema,
    }, ('epoch_utc', 'horizon_s', 'time_quantum_s', 'frame', 'scenario', 'config', 'profile'))
    # Профиль редактирует общий ModuleSelector; схема не ограничивает новые движки.
    scene['properties']['profile'] = {'type': 'object', 'x-hidden': True}
    schema = object_fields(title, {
        'type': {'const': 'ExperimentIntent', 'x-hidden': True}, 'name': label,
        'scenario': scene,
        'goals': object_fields('Программа наблюдений', {
            'name': {'type': 'string', 'default': 'goals', 'x-hidden': True},
            'items': {'type': 'object', 'title': 'Наблюдения', 'minProperties': 1,
                      'additionalProperties': goal, 'x-key-name': 'name'},
        }, ('items',)),
        'seed': {'type': 'integer', 'title': 'Зерно воспроизводимости', 'default': 42},
    }, ('type', 'name', 'scenario', 'goals'))
    draft = {'type': 'ExperimentIntent', 'name': '', 'seed': 42,
        'scenario': {'name': 'conditions', 'scenario': scenario, 'frame': frame, 'config': {},
            'profile': {'name': 'models', 'outer': 'nsga', 'scheduler': 'gds', 'twin': twin,
                        'observation': '', 'science': ''}, 'sandbox': True},
        'goals': {'name': 'goals', 'items': {}}}
    return InputForm(title=title, schema=schema, draft=draft)


def measurement_model_field():
    """Optional registered observation and inference providers shared by mounted instruments."""
    model = object_fields('Установленная модель измерения', {
        'observation': {'type': 'string', 'title': 'ID генератора L4.generate', 'minLength': 1},
        'parameters': {'type': 'object', 'title': 'Параметры модели', 'x-json': True},
        'science': {'type': 'string', 'title': 'ID обработчика L4.infer', 'minLength': 1},
        'science_config': {'type': 'object', 'title': 'Научные входы модели', 'x-json': True},
    }, ('observation', 'parameters'))
    return {'title': 'Цифровой двойник прибора для измерений',
            'anyOf': [{'type': 'null', 'title': 'Не задан'}, model]}
