"""Закрепление состава и входов: одно состояние не размножается по его ролям.

Вход хранится один раз. Ссылка на неподвижную цель не включает исполнение
всего входа, в котором она была описана. Физическая исполнимость — отдельная проверка.
"""
from copy import deepcopy
from datetime import datetime

from planner.runtime.system.inputs import (
    adapter_identity,
    adapters,
    describe_input,
    describe_with_adapter,
    checked_objects,
)
from planner.domain import DataProduct
from planner.errors import PlannerError
from planner.plugins.experiment.experiment_system import read_system, validate_system
from planner.ports.runtime_budget import check_budget
from planner.storage.local_project_store import digest

BINDINGS_FORMAT = 'experiment-bindings-1.0'


def _inventory(system, inputs, *, stored):
    """Вывести назначения и неполноту заново, не доверяя сохранённому флагу успеха."""
    roles = {item['id']: set(item['roles']) for item in system['components']}
    bindings = system.get('model_bindings', [])
    if set(inputs) != {row['input_ref'] for row in bindings}:
        raise PlannerError('SYSTEM_BINDING_INVALID', 'Набор входов не совпадает с привязками')
    expected_clock = (datetime.fromisoformat(system['epoch_utc']), system['horizon_s'])
    objects = {}
    for name, record in inputs.items():
        if stored and record['input_hash'] != digest(record['snapshot']):
            raise PlannerError('SYSTEM_BINDING_CHANGED', 'Снимок входа не соответствует закреплённой версии')
        description = record['description']
        if stored:
            objects[name] = checked_objects({key: description[key] for key in ('clock', 'objects')})
        else:
            objects[name] = {item['id']: item for item in description['objects']}
        clock = description['clock']
        if clock is not None and (datetime.fromisoformat(clock['epoch_utc']), clock['horizon_s']) != expected_clock:
            raise PlannerError('SYSTEM_BINDING_CLOCK_MISMATCH', 'У модели и эксперимента должны совпадать эпоха и горизонт', input_ref=name)
    assignments, owners, supplied, inverse, active = [], {}, {}, {}, set()
    for binding in bindings:
        name, component_id = binding['input_ref'], binding['component_id']
        description = inputs[name]['description']
        if binding.get('adapter') not in (None, description['adapter']):
            raise PlannerError('SYSTEM_BINDING_ADAPTER_CONFLICT', 'Один вход не может использовать разные описатели')
        object_id = binding['object_id']
        model_object = objects[name].get(object_id)
        if model_object is None:
            raise PlannerError('SYSTEM_BINDING_OBJECT_MISSING', 'Объект не объявлен входом модели', input_ref=name, object_id=object_id)
        key = (name, object_id)
        if inverse.setdefault(key, component_id) != component_id:
            raise PlannerError('SYSTEM_BINDING_IDENTITY_CONFLICT', 'Один объект модели назначен разным объектам эксперимента')
        provided = roles[component_id].intersection(model_object['roles'])
        if not provided:
            raise PlannerError('SYSTEM_BINDING_ROLE_MISMATCH', 'Модель не предоставляет ни одной роли объекта', component_id=component_id)
        dependent = 'state_owner_id' in model_object
        # A state has one model owner. Only static objects can share an identity across inputs.
        owner = key if model_object['stateful'] or dependent else None
        identity = None if owner else digest(model_object['identity'])
        previous, expected = owners.setdefault(component_id, (owner, identity))
        if previous != owner:
            raise PlannerError('SYSTEM_BINDING_MULTIPLE_STATES', 'Нельзя создать два независимых состояния одного физического объекта', component_id=component_id)
        if expected != identity:
            raise PlannerError('SYSTEM_BINDING_IDENTITY_CONFLICT', 'Общие данные объекта расходятся между входами', component_id=component_id)
        if owner:
            active.add(name)
        supplied.setdefault(component_id, set()).update(provided)
        assignments.append({**deepcopy(binding), 'adapter': description['adapter'],
                            'provided_roles': sorted(provided), 'stateful': model_object['stateful'],
                            **({'state_owner_id': model_object['state_owner_id']} if dependent else {})})
    # Назначение носителя может стоять после прибора. Не создавать новую
    # историю состояния только потому, что прибор имеет отдельный ID.
    for assignment in assignments:
        if 'state_owner_id' in assignment:
            assignment['state_owner_component_id'] = inverse.get((assignment['input_ref'], assignment['state_owner_id']))
    missing = {key: sorted(rest) for key, required in roles.items()
               if (rest := required - supplied.get(key, set()))}
    unclaimed = {name: [key for key, item in objects[name].items()
                        if item['stateful'] and (name, key) not in inverse] for name in sorted(active)}
    unclaimed = {name: values for name, values in unclaimed.items() if values}
    return {'assignments': assignments, 'missing_roles': missing, 'unclaimed_model_objects': unclaimed,
            'stateful_inputs': sorted(active), 'reference_inputs': sorted(set(inputs) - active),
            'bindings_complete': not missing and not unclaimed,
            'physical_inputs_checked': False, 'execution_checked': False}


def bind_system(planner, product):
    """Зафиксировать версии входов и проверить часы, роли и владельцев состояния.

    Общие неподвижные объекты допускают несколько входов только при одинаковой
    объявленной идентичности. Один вход сети сохраняется один раз для всех её
    станций. Неполные назначения возвращаются явно, без допуска к исполнению.
    """
    system = read_system(planner.materialize(product))
    available = adapters(planner.registry.application_plugins())
    bindings = system.get('model_bindings', [])
    selected = {}
    for binding in bindings:
        if binding.get('adapter') is not None:
            if selected.setdefault(binding['input_ref'], binding['adapter']) != binding['adapter']:
                raise PlannerError('SYSTEM_BINDING_ADAPTER_CONFLICT', 'Для одного входа выбраны разные описатели')
    inputs = {}
    for binding in bindings:
        check_budget()
        name = binding['input_ref']
        if name in inputs:
            continue
        item = planner.project.get_item(name)
        if item is None:
            raise PlannerError('SYSTEM_BINDING_INPUT_MISSING', 'Подготовленный вход отсутствует', input_ref=name)
        source = planner.materialize(item)
        description = describe_input(available, source, selected.get(name))
        snapshot = source.to_dict()
        inputs[name] = {'snapshot': deepcopy(snapshot), 'input_hash': digest(snapshot), 'description': description}
    inventory = _inventory(system, inputs, stored=False)
    from planner.runtime.system.workflow import snapshot_workflow
    workflow = snapshot_workflow(planner, system)
    data = {'schema_version': BINDINGS_FORMAT, 'content_fields': ['inputs'], 'system': system,
            'system_name': product.name, 'system_hash': digest(system), 'inputs': inputs, **inventory,
            **({'workflow': workflow} if workflow is not None else {})}
    return DataProduct(name=product.name + '-bindings', format_id=BINDINGS_FORMAT, data=data,
        provenance={'binding_hash': digest(data)},
        data_schema={'type': 'object', 'required': ['schema_version', 'system', 'inputs', 'assignments'],
                     'properties': {'schema_version': {'const': BINDINGS_FORMAT}}})


def read_bound_system(product, *, require_complete=False):
    """Прочитать неизменённую привязку, перепроверив её состав и выведенную полноту."""
    if not isinstance(product, DataProduct) or product.format_id != BINDINGS_FORMAT:
        raise PlannerError('SYSTEM_BINDING_INVALID', 'Нужна сохранённая привязка эксперимента')
    value = deepcopy(product.data)
    if (value.get('schema_version') != BINDINGS_FORMAT or product.provenance.get('binding_hash') != digest(value)
            or value.get('system_hash') != digest(value.get('system'))):
        raise PlannerError('SYSTEM_BINDING_CHANGED', 'Состав или привязки изменились после закрепления')
    try:
        validate_system(value['system'])
        expected = _inventory(value['system'], value['inputs'], stored=True)
        if any(value.get(key) != item for key, item in expected.items()):
            raise PlannerError('SYSTEM_BINDING_CHANGED', 'Сохранённая полнота не соответствует составу привязок')
    except (KeyError, TypeError, AttributeError) as error:
        raise PlannerError('SYSTEM_BINDING_INVALID', 'Неполные данные закреплённой привязки') from error
    if require_complete and not value['bindings_complete']:
        raise PlannerError('SYSTEM_BINDINGS_INCOMPLETE', 'Не все роли и состояния объектов связаны с моделями',
                           missing_roles=value['missing_roles'], unclaimed_model_objects=value['unclaimed_model_objects'])
    return value


def restore_bound_input(planner, product, input_ref):
    """Восстановить копию закреплённого входа с проверкой установленного описателя.

    Текущий одноимённый объект проекта не подменяет снимок. Восстановленный
    вход содержит собственную прежнюю программу; это ещё не компиляция общей
    программы system.observations/transfers и не команда её исполнения.
    """
    value = read_bound_system(planner.materialize(product))
    return restore_model(planner, value, input_ref)[0]


def restore_model(planner, value, input_ref):
    """Restore one model from the private snapshot returned by read_bound_system."""
    if input_ref not in value['inputs']:
        raise PlannerError('SYSTEM_BINDING_INPUT_MISSING', 'Вход не входит в сохранённую привязку')
    record, plugins = value['inputs'][input_ref], planner.registry.application_plugins()
    description = record['description']
    adapter = adapters(plugins).get(description['adapter'])
    if adapter is None or adapter_identity(adapter) != description['implementation']:
        raise PlannerError('SYSTEM_BINDING_VERSION_MISMATCH', 'Описатель входа изменился; подготовьте новую привязку')
    source = adapter.input_type.from_dict(deepcopy(record['snapshot']))
    if describe_with_adapter(adapter, source) != description:
        raise PlannerError('SYSTEM_BINDING_DESCRIPTION_CHANGED', 'Объекты закреплённого входа описываются иначе')
    return source, adapter
