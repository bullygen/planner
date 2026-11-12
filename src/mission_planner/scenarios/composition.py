"""Сборка общего состава эксперимента для блокнота и декларативной формы.

Физические расчёты принадлежат подключаемым моделям. Здесь задаются только
участники, размещение приборов, наблюдательные связи и задания доставки.
"""
from copy import deepcopy

from mission_planner.app.input_forms import InputForm
from mission_planner.plugins.experiment.experiment_system import (
    SYSTEM_FORMAT,
    system_product,
    system_schema,
    validate_system,
)


def compose_experiment(name, *, system_id, epoch_utc, horizon_s, components,
                       mounts=(), connections=(), observations=(), transfers=(), workflow_ref=None,
                       model_bindings=None, objectives=None, planning=None, seed=None, constraints=None,
                       optimization=None):
    """Собрать обычный DataProduct из описаний одной физической системы.

    ``components`` содержит уникальные ID и роли; ``mounts`` — положения
    приборов в системах носителей. Наблюдения ссылаются на приборы и цель,
    передачи — на линию и данные конкретных участников наблюдений.
    ``workflow_ref`` необязательно указывает имя сохранённого PipelineDefinition,
    но этот вызов не запускает последовательность операций или симуляторы.
    ``constraints`` принимает стандартные обязательные формулы ConstraintSpec
    или их словари; start и duration выражаются в секундах. Приоритет и
    допустимость пропуска задаются в каждой строке observations.
    """
    value = {'schema_version': SYSTEM_FORMAT, 'system_id': system_id, 'epoch_utc': epoch_utc,
        'horizon_s': horizon_s, 'components': list(components), 'mounts': list(mounts),
        'connections': list(connections), 'observations': list(observations), 'transfers': list(transfers)}
    if workflow_ref is not None:
        value['workflow_ref'] = workflow_ref
    if model_bindings is not None:
        value['model_bindings'] = list(model_bindings)
    if objectives is not None:
        value['objectives'] = list(objectives)
    if planning is not None:
        value['planning'] = deepcopy(planning)
    if seed is not None:
        value['seed'] = seed
    if optimization is not None:
        value['optimization'] = deepcopy(optimization)
    if constraints is not None:
        value['constraints'] = [item.to_dict() if hasattr(item, 'to_dict') else deepcopy(item) for item in constraints]
    return system_product(name, value)


def _validate_form(entity):
    validate_system(entity['data'])


def _prepare_form(entity):
    """Новая версия состава получает текущую схему того же стандартного формата."""
    entity['data_schema'] = system_schema()
    return entity


def _validate_context(entity, planner):
    """Поля поиска и алгоритм проверяются относительно того же проекта."""
    if 'optimization' not in entity['data']:
        return
    from mission_planner.errors import PlannerError
    from mission_planner.plugins.experiment.design_form import checked_design_settings
    if planner is None:
        raise PlannerError('INPUT_FORM_CONTEXT_REQUIRED', 'Для проверки параметров поиска нужен проект')
    checked_design_settings(planner, system_product(entity['name'], entity['data']), entity['data']['optimization'])


def system_input_form():
    """Общая форма состава: никакие аппараты и физические числа не подставляются."""
    schema = {'type': 'object', 'title': 'Состав и связи эксперимента',
        'description': 'Сохранение проверяет состав и ссылки. Расчёт использует зарегистрированную подготовку программы и модели выбранного входа; неподдерживаемые сочетания дают явный отказ.',
        'required': ['type', 'name', 'format_id', 'data'], 'properties': {
            'type': {'const': 'DataProduct', 'x-hidden': True},
            'format_id': {'const': SYSTEM_FORMAT, 'x-hidden': True},
            'name': {'type': 'string', 'title': 'Имя версии эксперимента', 'minLength': 1},
            'data': system_schema(),
        }}
    draft = {'type': 'DataProduct', 'format_id': SYSTEM_FORMAT, 'name': '', 'data_schema': system_schema(),
        'data': {'schema_version': SYSTEM_FORMAT, 'system_id': '', 'components': [], 'mounts': [],
                 'connections': [], 'observations': [], 'transfers': []}}
    return InputForm(title='Состав и связи эксперимента', schema=schema, draft=deepcopy(draft),
                     validate=_validate_form, prepare=_prepare_form, validate_context=_validate_context)
