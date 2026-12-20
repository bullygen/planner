"""Общие поля постановки наблюдений для предметных форм ввода."""
from planner.runtime.catalogue.input_forms import InputForm


def vector_fields(title, labels, units):
    """Компоненты фиксированного вектора видны сразу; единицы могут различаться."""
    if isinstance(labels, int):
        labels = [f"Компонента {i + 1}" for i in range(labels)]
    if isinstance(units, str):
        units = [units] * len(labels)
    return {'type': 'array', 'title': title, 'minItems': len(labels), 'maxItems': len(labels),
            'prefixItems': [number(label, unit) for label, unit in zip(labels, units, strict=True)], 'items': False}


def array(title, items, minimum=0, **extra):
    """Список однотипных элементов, который пользователь заполняет явно."""
    return {'type': 'array', 'title': title, 'items': items, 'minItems': minimum, **extra}


def string_field(title, **options):
    return {'type': 'string', 'title': title, 'minLength': 1, **options}


def enum_field(title, labels, **options):
    return {'type': 'string', 'title': title, 'enum': list(labels), 'x-enum-labels': labels, **options}


def program_goal_field(title="Наблюдение или передача"):
    """Ссылка на задание общей программы для временных условий и условий состояния."""
    return {**string_field(title, pattern=r"\S"),
            "x-options-from": {"paths": [["data", "observations"], ["data", "transfers"]], "value": "id"}}


def approval_field():
    return enum_field('Состояние правила', {'draft': 'Черновик', 'released': 'Разрешено для применения'},
                      default='draft')


def kind_variants(required, optional=None):
    """Каждый вариант запрещает поля остальных, включая необязательные."""
    optional = optional or {}
    variants = []
    for kind, fields in required.items():
        properties = {'kind': {'const': kind}}
        for other, names in required.items():
            if other != kind:
                properties.update(dict.fromkeys(names, False))
                properties.update(dict.fromkeys(optional.get(other, ()), False))
        variants.append({'properties': properties, 'required': list(fields)})
    return variants


def number(title, unit=None, **bounds):
    """Конечный числовой ввод с единицей, без физического значения по умолчанию."""
    return {'type': 'number', 'title': title, **({'x-unit': unit} if unit else {}), **bounds}


def object_fields(title, properties, required=()):
    """Группа полей; дополнительные поля сохраняются для расширенных входов."""
    return {'type': 'object', 'title': title, 'properties': properties, 'required': list(required)}


def required_group(title, properties):
    """Вся группа обязательна в том порядке, в котором объявлены поля."""
    return object_fields(title, properties, properties)


def earth_orientation_fields():
    return required_group('Параметры вращения Земли', {
        'xp_rad': number('Полюс X', 'rad'),
        'yp_rad': number('Полюс Y', 'rad'),
        'dut1_s': number('UT1 − UTC', 's'),
    })


def intent_form(*, title, scenario, frame, config_schema, twin, goal_kinds,
                source_options=None, resource_options=None, parameters=None, validate=None):
    """Самостоятельный опыт с редактируемой программой наблюдений."""
    window = object_fields('Окно наблюдения', {
        'name': {'const': 'window', 'default': 'window', 'x-hidden': True},
        'start_s': number('Начало окна', 's', minimum=0),
        'end_s': number('Конец окна', 's', exclusiveMinimum=0),
    }, ('start_s', 'end_s'))
    target = string_field('Источник')
    resource = {'type': 'string', 'minLength': 1}
    if source_options is not None:
        target['x-options-from'] = source_options
    if resource_options is not None:
        resource['x-options-from'] = resource_options
    goal = object_fields('Наблюдение', {
        'name': {**string_field('Имя'), 'x-hidden': True},
        'target_id': target,
        'kind': {'type': 'string', 'title': 'Действие', 'enum': list(goal_kinds), 'default': goal_kinds[0]},
        'duration_s': number('Длительность', 's', exclusiveMinimum=0),
        'windows': array('Разрешённые окна', window, 1),
        'resources': array('Ресурсы', resource, 1, uniqueItems=True),
        'priority': number('Приоритет', minimum=0, default=1),
        'optional': {'type': 'boolean', 'title': 'Можно пропустить', 'default': False},
    }, ('name', 'target_id', 'kind', 'duration_s', 'windows', 'resources'))
    if parameters is not None:
        goal['properties']['parameters'] = parameters
    return physical_input_form(title=title, scenario=scenario, frame=frame, config_schema=config_schema,
                               twin=twin, goal=goal, validate=validate)


def physical_input_form(*, title, scenario, frame, config_schema, twin, goal=None, validate=None, prepare=None):
    """Без собственной формы цели модель получает наблюдения из состава опыта."""
    name = {'type': 'string', 'default': 'goals', 'x-hidden': True}
    if goal is None:
        goals = {'type': 'object', 'x-hidden': True, 'required': ['items'],
                 'properties': {'name': name, 'items': {'type': 'object', 'maxProperties': 0}}}
    else:
        goals = object_fields('Программа наблюдений', {
            'name': name,
            'items': {'type': 'object', 'title': 'Наблюдения', 'minProperties': 1,
                      'additionalProperties': goal, 'x-key-name': 'name'},
        }, ('items',))
    scene = object_fields('Условия опыта', {
        'name': {'type': 'string', 'default': 'conditions', 'x-hidden': True},
        'epoch_utc': {'type': 'string', 'title': 'Начало сеанса, UTC', 'minLength': 1,
                      'description': 'Полная эпоха ISO: год-месяц-деньTчасы:минуты:секундыZ.'},
        'horizon_s': number('Горизонт', 's', exclusiveMinimum=0),
        'time_quantum_s': number('Шаг расписания', 's', exclusiveMinimum=0),
        'frame': {'const': frame, 'x-hidden': True},
        'scenario': {'const': scenario, 'x-hidden': True},
        'config': config_schema,
        # Профиль редактирует общий ModuleSelector.
        'profile': {'type': 'object', 'x-hidden': True},
    }, ('epoch_utc', 'horizon_s', 'time_quantum_s', 'frame', 'scenario', 'config', 'profile'))
    schema = object_fields(title, {
        'type': {'const': 'ExperimentIntent', 'x-hidden': True}, 'name': string_field('Имя'),
        'scenario': scene,
        'goals': goals,
        'seed': {'type': 'integer', 'title': 'Зерно воспроизводимости', 'default': 42},
    }, ('type', 'name', 'scenario', 'goals'))
    if goal is None:
        schema['description'] = 'Здесь задаются физические условия и оборудование. Программу наблюдений и передач задайте в составе эксперимента.'
        scene['properties']['sandbox'] = {
            'type': 'boolean', 'title': 'Проектный или учебный режим проверки',
            'description': 'Допускает короткие контрольные наблюдения и предварительные измерения. Не означает аппаратный допуск.',
        }
    draft = {'type': 'ExperimentIntent', 'name': '', 'seed': 42,
        'scenario': {'name': 'conditions', 'scenario': scenario, 'frame': frame, 'config': {},
            'profile': {'name': 'models', 'outer': 'nsga', 'scheduler': 'gds', 'twin': twin,
                        'observation': '', 'science': ''}, 'sandbox': True},
        'goals': {'name': 'goals', 'items': {}}}
    return InputForm(title=title, schema=schema, draft=draft, validate=validate, prepare=prepare)


def measurement_model_field():
    """Optional registered observation and inference providers shared by mounted instruments."""
    model = object_fields('Установленная модель измерения', {
        'observation': string_field('ID генератора L4.generate'),
        'parameters': {'type': 'object', 'title': 'Параметры модели', 'x-json': True},
        'science': string_field('ID обработчика L4.infer'),
        'science_config': {'type': 'object', 'title': 'Научные входы модели', 'x-json': True},
    }, ('observation', 'parameters'))
    return {'title': 'Цифровой двойник прибора для измерений',
            'anyOf': [{'type': 'null', 'title': 'Не задан'}, model]}
