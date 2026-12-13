"""Сборка общего состава эксперимента для блокнота и декларативной формы.

Физические расчёты принадлежат подключаемым моделям. Здесь задаются только
участники, размещение приборов, наблюдательные связи и задания доставки.
"""
from copy import deepcopy

from planner.runtime.catalogue.input_forms import InputForm
from planner.plugins.experiment.workflow_form import analysis_workflow
from planner.plugins.experiment.experiment_system import (
    SYSTEM_FORMAT,
    system_product,
    system_schema,
    validate_system,
)


def compose_experiment(name, *, system_id, epoch_utc, horizon_s, components,
                       mounts=(), connections=(), observations=(), transfers=(), workflow_ref=None,
                       model_bindings=None, objectives=None, planning=None, seed=None, constraints=None,
                       optimization=None, state_conditions=None, joint_science=None):
    """Собрать обычный DataProduct из описаний одной физической системы.

    ``components`` содержит уникальные ID и роли; ``mounts`` — положения
    приборов в системах носителей. Наблюдения ссылаются на приборы и цель,
    передачи — на линию и данные конкретных участников наблюдений.
    ``workflow_ref`` необязательно указывает имя сохранённого PipelineDefinition,
    но этот вызов не запускает последовательность операций или симуляторы.
    ``constraints`` принимает обычные временные условия и предпочтения
    ConstraintSpec. ``state_conditions`` связывает проверки по отсчётам L3
    с объектами и заданиями. ``optimization`` сохраняет параметры поиска L1.
    Приоритет, допустимость пропуска и индивидуальные научные требования
    scientific_value/urgency/partial_science_allowed задаются в observations;
    последние требуют поддержки выбранного предметного компилятора.
    """
    value = {'schema_version': SYSTEM_FORMAT, 'system_id': system_id, 'epoch_utc': epoch_utc,
        'horizon_s': horizon_s, 'components': list(components), 'mounts': list(mounts),
        'connections': list(connections), 'observations': list(observations), 'transfers': list(transfers)}
    if joint_science is not None:
        value['joint_science'] = deepcopy(joint_science)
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
    if state_conditions is not None:
        value['state_conditions'] = deepcopy(list(state_conditions))
    if constraints is not None:
        value['constraints'] = [item.to_dict() if hasattr(item, 'to_dict') else deepcopy(item) for item in constraints]
    return system_product(name, value)


def _validate_form(entity):
    validate_system(entity['data'])


def revise_program_time(product, *, name, request_id, start_s, duration_s=None):
    """Подготовить новую версию времени наблюдения/передачи без запуска моделей.

    start_s — секунды от эпохи опыта; None возвращает выбор времени L2.
    duration_s=None сохраняет длительность. Допустимое window_s сохраняется.
    Результат следует сохранить через planner.configure: там проверяется сетка
    и перевод в нативные цели относительно текущего проекта.
    """
    return revise_program_times(product, name=name, timings={request_id: (start_s, duration_s)})


def revise_program_times(product, *, name, timings):
    """Revise the source requests together, retaining their original allowed windows."""
    from planner.errors import PlannerError
    from planner.plugins.experiment.experiment_system import read_system
    from planner.storage.local_project_store import digest
    value = read_system(product)
    if not name or name == product.name:
        raise PlannerError('CONFIG_NAME_EXISTS', 'Изменению программы нужно новое имя')
    rows = {row['id']: row for row in [*value['observations'], *value['transfers']]}
    for request_id, (start_s, duration_s) in timings.items():
        if request_id not in rows:
            raise PlannerError('SYSTEM_REQUEST_UNKNOWN', 'Задание отсутствует в общей программе', request_id=request_id)
        row = rows[request_id]
        if duration_s is not None:
            row['duration_s'] = duration_s
        if start_s is None:
            row.pop('start_s', None)
        else:
            row['start_s'] = start_s
    result = system_product(name, value)
    result.provenance['program_revision'] = {'source_name': product.name, 'source_hash': digest(product.data)}
    return result


def _prepare_form(entity):
    """Новая версия состава получает текущую схему того же стандартного формата."""
    entity['data_schema'] = system_schema()
    return entity


def _validate_context(entity, planner):
    """Поиск, состояние и требования наблюдений сверяются с входами проекта."""
    from planner.runtime.system.requirements import observation_parameters
    needs_program = bool(entity['data'].get('state_conditions')) or any(
        observation_parameters(row) for row in entity['data']['observations']) or any(
        'start_s' in row for row in [*entity['data']['observations'], *entity['data']['transfers']])
    if 'optimization' not in entity['data'] and not needs_program and not entity['data'].get('workflow_ref'):
        return
    from planner.errors import PlannerError
    from planner.plugins.experiment.design_form import checked_design_settings
    if planner is None:
        raise PlannerError('INPUT_FORM_CONTEXT_REQUIRED', 'Для проверки привязок нужен проект')
    product = system_product(entity['name'], entity['data'])
    from planner.runtime.system.workflow import snapshot_workflow
    snapshot_workflow(planner, entity['data'])
    bound = None
    if 'optimization' in entity['data']:
        bound = checked_design_settings(planner, product, entity['data']['optimization'])
    if needs_program:
        from planner.runtime.system.programs import compile_system_program
        from planner.plugins.experiment.system_bindings import bind_system
        compile_system_program(planner, bound if bound is not None else bind_system(planner, product))


def system_input_form():
    """Общая форма состава: никакие аппараты и физические числа не подставляются."""
    physical_fields = system_schema()
    physical_fields['properties']['workflow_ref']['description'] = (
        'Укажите шаги обработки после L2 и L3. На вход @execution поступает результат моделирования.'
    )
    schema = {'type': 'object', 'title': 'Состав и связи эксперимента',
        'description': 'Сохранение проверяет состав и ссылки. Расчёт использует зарегистрированную подготовку программы и модели выбранного входа; неподдерживаемые сочетания дают явный отказ.',
        'required': ['type', 'name', 'format_id', 'data'], 'properties': {
            'type': {'const': 'DataProduct', 'x-hidden': True},
            'format_id': {'const': SYSTEM_FORMAT, 'x-hidden': True},
            'name': {'type': 'string', 'title': 'Название эксперимента', 'minLength': 1},
            'data': physical_fields,
        }}
    draft = {'type': 'DataProduct', 'format_id': SYSTEM_FORMAT, 'name': '', 'data_schema': system_schema(),
        'data': {'schema_version': SYSTEM_FORMAT, 'system_id': '', 'components': [], 'mounts': [],
                 'connections': [], 'observations': [], 'transfers': []}}
    return InputForm(title='Состав и связи эксперимента', schema=schema, draft=deepcopy(draft),
                     validate=_validate_form, prepare=_prepare_form, validate_context=_validate_context)
