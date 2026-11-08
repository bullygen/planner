"""Общие поля постановки наблюдений для предметных форм ввода."""
from mission_planner.app.input_forms import InputForm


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
