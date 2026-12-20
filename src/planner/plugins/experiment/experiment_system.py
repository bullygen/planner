"""Общий состав эксперимента: физические объекты, размещение и связи.

Контракт хранит одну идентичность объекта независимо от его ролей в опыте.
Проверка состава не исполняет двойники и не удостоверяет радиовидимость.
"""
import json
import math
from copy import deepcopy
from datetime import datetime
from functools import lru_cache

from jsonschema import Draft202012Validator

from planner.domain import DataProduct
from planner.domain.rules.observation_conditions import GROUPS
from planner.errors import PlannerError
from planner.ports.schema import check_schema
from planner.plugins.experiment.design.variables import design_schema
from planner.plugins.experiment.forms.conditions import condition_schema
from planner.plugins.experiment.forms.state_conditions import state_condition_schema

SYSTEM_FORMAT = 'experiment-system-1.0'
ROLES = ('carrier', 'instrument', 'transmitter', 'receiver', 'target', 'processor')


def catalogue_targets(sources):
    """Единое представление неподвижного источника для моделей станции и аппарата."""
    from planner.physics.astrometry.geometry import source_coordinates
    for source in sources:
        ra, dec = source_coordinates(source)
        identity = source['source_id']
        yield {'id': 'source:' + identity, 'title': source.get('name') or identity,
               'roles': ['target'], 'stateful': False, 'identity': {'frame': 'ICRF', 'ra_rad': ra, 'dec_rad': dec}}


def rename_references(data, renamed):
    """Rebind a world's model inputs in place without changing scientific identities."""
    def replace(node):
        if isinstance(node, dict):
            for key, value in node.items():
                if key == 'input_ref' and isinstance(value, str) and value in renamed:
                    node[key] = renamed[value]
                else:
                    replace(value)
        elif isinstance(node, list):
            for row in node:
                replace(row)

    replace(data)
    # Участник без input_ref ссылается на одноимённый борт. При копировании сохраняем имя участника.
    joint = data.get('joint_science')
    if not isinstance(joint, dict) or joint.get('observation') != 'array_visibility':
        return
    config = joint.get('config')
    participants = config.get('participants') if isinstance(config, dict) else None
    if isinstance(participants, dict):
        for name, spec in participants.items():
            if isinstance(spec, dict) and 'station_id' not in spec and renamed.get(name, name) != name:
                spec.setdefault('input_ref', renamed[name])


def _object(title, properties, required):
    return {'type': 'object', 'title': title, 'properties': properties,
            'required': list(required), 'additionalProperties': False}


def _text(title):
    return {'type': 'string', 'title': title, 'minLength': 1, 'pattern': r'\S'}


def _vector(title, unit, count):
    return {'type': 'array', 'title': title, 'minItems': count, 'maxItems': count,
            'items': {'type': 'number', 'title': 'Компонента', 'x-unit': unit}}


def _ref(title):
    return {**_text(title), 'x-options-from': {'path': ['data', 'components'], 'value': 'id', 'label': 'title'}}


@lru_cache(maxsize=1)
def _validator():
    component = _object('Объект', {
        'id': _text('Идентификатор'), 'title': _text('Название'), 'kind': _text('Вид объекта'),
        'roles': {'type': 'array', 'title': 'Роли объекта', 'minItems': 1, 'uniqueItems': True,
            'items': {'type': 'string', 'title': 'Роль', 'enum': list(ROLES), 'x-enum-labels': {
                'carrier': 'Носитель', 'instrument': 'Научный прибор', 'transmitter': 'Передатчик',
                'receiver': 'Получатель данных', 'target': 'Цель наблюдения', 'processor': 'Обработчик данных'}}},
        'input_ref': _text('Сохранённый вход физической модели'),
    }, ('id', 'title', 'kind', 'roles'))
    mount = _object('Размещение прибора', {
        'instrument_id': _ref('Прибор'), 'carrier_id': _ref('Носитель'),
        'position_m': _vector('Положение в системе носителя: X, Y, Z', 'm', 3),
        'quaternion_wxyz': _vector('Поворот осей прибора в систему носителя: w, x, y, z', '1', 4),
    }, ('instrument_id', 'carrier_id', 'position_m', 'quaternion_wxyz'))
    connection = _object('Линия передачи данных', {
        'id': _text('Идентификатор линии'), 'transmitter_id': _ref('Передатчик'),
        'receiver_id': _ref('Получатель'), 'input_ref': _text('Сохранённые параметры линии'),
    }, ('id', 'transmitter_id', 'receiver_id'))
    observation = _object('Совместное наблюдение', {
        'id': _text('Идентификатор наблюдения'), 'target_id': _ref('Цель наблюдения'),
        'instrument_ids': {'type': 'array', 'title': 'Приборы-участники', 'minItems': 1,
                           'uniqueItems': True, 'items': _ref('Прибор')},
        'window_s': _vector('Допустимое окно: начало, конец', 's', 2),
        'duration_s': {'type': 'number', 'title': 'Длительность наблюдения', 'x-unit': 's', 'exclusiveMinimum': 0},
        'start_s': {'type': 'number', 'title': 'Выбранное начало', 'x-unit': 's', 'minimum': 0,
            'description': 'Точное начало внутри допустимого окна. Удалите поле, чтобы время снова выбирал планировщик.'},
        'priority': {'type': 'number', 'title': 'Приоритет этого наблюдения', 'minimum': 0,
                     'description': 'Если не задан, используются согласованные приоритеты входов моделей.'},
        'scientific_value': {'type': 'number', 'title': 'Заданная ценность полного наблюдения',
            'minimum': 0, 'x-unit': '1',
            'description': 'Вес для учёта выполненной программы, не чувствительность или точность измерения. Нужна поддержка модели; без поля сохраняется значение входа.'},
        'urgency': {'type': 'number', 'title': 'Заданный вес срочности', 'minimum': 0, 'x-unit': '1',
            'description': 'Отдельный вес выполнения; не срок доставки и не обязательное временное окно. Нужна поддержка модели.'},
        'partial_science_allowed': {'type': 'boolean', 'title': 'Учитывать неполную экспозицию',
            'description': 'Разрешить обработчику учитывать пригодную часть данных. Не отменяет ограничения исполнения и доставки. Без поля действует контракт прибора.'},
        'optional': {'type': 'boolean', 'title': 'Можно пропустить', 'default': False,
                     'description': 'Наблюдение для обязательной передачи данных всё равно требуется выполнить.'},
        'predicates': {**_object('Назначение условий наблюдения', {
            key: {'type': 'array', 'title': title, 'uniqueItems': True, 'items': {
                **_text('Условие'), 'x-options-from': {'path': ['data', 'constraints'], 'value': 'name'}}}
            for key, title in zip(GROUPS, ('Окружение', 'Носитель', 'Наука', 'Условия наблюдения', 'Срочность', 'Прочие'), strict=True)
        }, ()), 'description': 'Необязательная группировка ссылок для отчёта. Формулы проверяются по указанным в них заданиям и без этой группировки.'},
    }, ('id', 'target_id', 'instrument_ids', 'duration_s'))
    transfer = _object('Задание передачи', {
        'id': _text('Идентификатор передачи'),
        'connection_id': {**_text('Линия'), 'x-options-from': {'path': ['data', 'connections'], 'value': 'id'}},
        'observation_ids': {'type': 'array', 'title': 'Наблюдения', 'minItems': 1, 'uniqueItems': True,
            'items': {**_text('Наблюдение'), 'x-options-from': {'path': ['data', 'observations'], 'value': 'id'}}},
        'instrument_ids': {'type': 'array', 'title': 'Приборы — источники данных', 'minItems': 1,
                           'uniqueItems': True, 'items': _ref('Прибор')},
        'window_s': _vector('Окно передачи: начало, конец', 's', 2),
        'duration_s': {'type': 'number', 'title': 'Длительность контакта', 'x-unit': 's', 'exclusiveMinimum': 0},
        'start_s': {'type': 'number', 'title': 'Выбранное начало контакта', 'x-unit': 's', 'minimum': 0,
            'description': 'Точное начало внутри окна; требует явно заданной длительности контакта.'},
        'deadline_s': {'type': 'number', 'title': 'Срок поступления', 'x-unit': 's', 'exclusiveMinimum': 0},
    }, ('id', 'connection_id', 'observation_ids', 'instrument_ids', 'deadline_s'))
    binding = _object('Привязка входа модели', {
        'component_id': _ref('Объект эксперимента'),
        'input_ref': {**_text('Сохранённый вход модели'), 'x-project-input': True},
        'object_id': {**_text('Объект внутри модели'), 'x-input-objects-from': 'input_ref',
                      'x-input-adapter-from': 'adapter'},
        'adapter': {**_text('Способ подключения входа'), 'x-input-adapters-from': 'input_ref'},
    }, ('component_id', 'input_ref', 'object_id'))
    def collection(title, item, unique=None):
        return {'type': 'array', 'title': title, 'items': item,
                **({'x-unique-key': unique} if unique else {})}
    schema = _object('Состав эксперимента', {
        'schema_version': {'const': SYSTEM_FORMAT, 'x-hidden': True},
        'system_id': _text('Имя системы'),
        'epoch_utc': {**_text('Начало общей шкалы времени, UTC'),
            'pattern': r'^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|\+00:00)$'},
        'horizon_s': {'type': 'number', 'title': 'Горизонт опыта', 'x-unit': 's', 'exclusiveMinimum': 0},
        'components': {**collection('Объекты', component, 'id'), 'minItems': 1},
        'mounts': collection('Размещение приборов', mount),
        'connections': collection('Линии передачи', connection, 'id'),
        'observations': collection('Программа наблюдений', observation, 'id'),
        'transfers': collection('Программа доставки', transfer, 'id'),
        'model_bindings': collection('Входы моделей и объекты', binding),
        'constraints': collection('Условия и предпочтения программы', condition_schema(), 'name'),
        'state_conditions': collection('Условия состояния моделей', state_condition_schema(), 'name'),
        'objectives': collection('Общие критерии расписания', _object('Критерий', {
            'name': _text('Имя критерия'), 'metric': _text('Показатель'), 'unit': _text('Единица'),
            'source': {'type': 'string', 'enum': ['planning','science'], 'title': 'Источник показателя', 'default': 'planning'},
            'direction': {'type': 'string', 'enum': ['min','max'], 'title': 'Направление улучшения'},
        }, ('name','metric','unit','source','direction'))),
        'seed': {'type': 'integer', 'minimum': 0, 'title': 'Зерно общего поиска', 'default': 42},
        'optimization': design_schema(),
        'planning': _object('Настройки общего поиска', {
            key: {'type': 'integer', 'minimum': 1, 'title': title} for key,title in (
                ('max_checks','Предел физических проверок'), ('max_grid_cells','Предел размера сетки'),
                ('iterations','Итерации GDS'), ('restarts','Старты GDS'), ('repair_steps','Шаги исправления GDS'))}, ()),
        'joint_science': _object('Совместные измерения и обработка L4', {
            'observation': _text('Модель общих измерений'), 'science': _text('Обработка набора измерений'),
            'config': {'type':'object', 'title':'Параметры научной модели', 'additionalProperties': True},
        }, ('observation', 'science', 'config')),
        'workflow_ref': {**_text('Обработка результата'), 'x-project-types': ['PipelineDefinition'],
            'x-empty-label': 'Без дополнительной обработки',
            'description': 'Сохранённые шаги выполняются после L2/L3. Их вход @execution — результат опыта; версии шагов закрепляются вместе с входами.'},
    }, ('schema_version', 'system_id', 'epoch_utc', 'horizon_s', 'components', 'mounts',
        'connections', 'observations', 'transfers'))
    check_schema(schema)
    return Draft202012Validator(schema)


def system_schema():
    """Вернуть независимую JSON-схему состава; единицы входят в описания полей."""
    return deepcopy(_validator().schema)


def _error(message, **details):
    raise PlannerError('EXPERIMENT_SYSTEM_INVALID', message, **details)


def _index(rows, section):
    result = {}
    for row in rows:
        identity = row['id']
        if not identity.strip() or identity in result:
            _error('Идентификаторы внутри раздела должны быть разными и непустыми', section=section)
        result[identity] = row
    return result


def validate_system(value):
    """Проверить роли, ссылки, размещение и временные интервалы без модели физики.

    Возвращает индекс объектов и размещений для чтения; вход не меняет.
    Передача относится к указанным приборам конкретных наблюдений. Эта версия
    описывает прямую передачу с их носителя; ретрансляция здесь не выводится.
    """
    try:
        json.dumps(value, allow_nan=False)
        issue = next(_validator().iter_errors(value), None)
    except (TypeError, ValueError, OverflowError, RecursionError) as error:
        raise PlannerError('EXPERIMENT_SYSTEM_INVALID', 'Нужны конечные JSON-данные состава') from error
    if issue:
        _error('Заполните поля состава в соответствии со схемой', field=list(issue.absolute_path))
    try:
        epoch = datetime.fromisoformat(value['epoch_utc'])
        if epoch.utcoffset() is None or epoch.utcoffset().total_seconds() != 0:
            raise ValueError('UTC')
    except ValueError as error:
        raise PlannerError('EXPERIMENT_SYSTEM_INVALID', 'Нужна эпоха с явным UTC') from error
    components = _index(value['components'], 'components')
    connections = _index(value['connections'], 'connections')
    observations = _index(value['observations'], 'observations')
    transfers = _index(value['transfers'], 'transfers')
    if set(observations) & set(transfers):
        _error('Идентификаторы наблюдений и передач должны различаться')
    from planner.runtime.system.requirements import validate_requirements
    validate_requirements(value)
    from planner.runtime.system.state import validate_state_conditions
    validate_state_conditions(value)
    parents = {}
    bindings_seen = set()
    for binding in value.get('model_bindings', []):
        key = (binding['component_id'], binding['input_ref'], binding['object_id'])
        if binding['component_id'] not in components or key in bindings_seen:
            _error('Привязки требуют существующих объектов и не должны повторяться')
        bindings_seen.add(key)
    def component(identity, role):
        if identity not in components or role not in components[identity]['roles']:
            _error('Связь должна указывать на существующий объект нужной роли', component_id=identity, role=role)
        return components[identity]
    def owner(identity):
        seen = set()
        while identity in parents:
            if identity in seen:
                _error('Размещение приборов содержит цикл', component_id=identity)
            seen.add(identity)
            identity = parents[identity]
        return identity
    for mount in value['mounts']:
        instrument, carrier = mount['instrument_id'], mount['carrier_id']
        if instrument not in components or not set(components[instrument]['roles']) & {'instrument', 'transmitter', 'receiver'}:
            _error('Размещать можно наблюдательный прибор, передатчик или приёмник', component_id=instrument)
        component(carrier, 'carrier')
        if instrument == carrier or instrument in parents:
            _error('Прибор должен иметь одного отличного от него носителя', component_id=instrument)
        try:
            norm = math.hypot(*mount['quaternion_wxyz'])
        except OverflowError:
            _error('Компоненты кватерниона выходят за числовой диапазон', component_id=instrument)
        if not math.isclose(norm, 1., abs_tol=1e-8, rel_tol=0):
            _error('Поворот размещения задаётся единичным кватернионом w,x,y,z', component_id=instrument)
        parents[instrument] = carrier
    owners = {identity: owner(identity) for identity in components}
    for identity, item in components.items():
        if 'instrument' in item['roles'] and identity not in parents and 'carrier' not in item['roles']:
            _error('Укажите носитель прибора или его самостоятельную роль носителя', component_id=identity)
    for connection in connections.values():
        component(connection['transmitter_id'], 'transmitter')
        component(connection['receiver_id'], 'receiver')
        if connection['transmitter_id'] == connection['receiver_id']:
            _error('Передатчик и получатель линии должны различаться', connection_id=connection['id'])
    def interval(row):
        start, end = row.get('window_s', (0., value['horizon_s']))
        if not 0 <= start < end <= value['horizon_s']:
            _error('Окно должно лежать внутри общего горизонта', item_id=row['id'])
        if 'start_s' in row and ('duration_s' not in row or not
                start <= row['start_s'] < row['start_s'] + row['duration_s'] <= end):
            _error('Выбранное начало и длительность должны помещаться в допустимое окно', item_id=row['id'])
        return start, end
    for observation in observations.values():
        component(observation['target_id'], 'target')
        for instrument in observation['instrument_ids']:
            component(instrument, 'instrument')
        start, end = interval(observation)
        if start + observation['duration_s'] > end:
            _error('Длительность наблюдения не помещается в окно', observation_id=observation['id'])
    for transfer in value['transfers']:
        if transfer['connection_id'] not in connections:
            _error('Задание передачи ссылается на отсутствующую линию', transfer_id=transfer['id'])
        start, end = interval(transfer)
        if 'duration_s' in transfer and start + transfer['duration_s'] > end:
            _error('Длительность контакта не помещается в окно', transfer_id=transfer['id'])
        if not transfer.get('start_s', start) < transfer['deadline_s'] <= value['horizon_s']:
            _error('Срок поступления должен быть позже начала окна и внутри горизонта', transfer_id=transfer['id'])
        transmitter = connections[transfer['connection_id']]['transmitter_id']
        for instrument in transfer['instrument_ids']:
            component(instrument, 'instrument')
            if owners[instrument] != owners[transmitter]:
                _error('Для прямой передачи прибор и передатчик должны иметь общего носителя', transfer_id=transfer['id'])
        for observation_id in transfer['observation_ids']:
            if observation_id not in observations or not set(transfer['instrument_ids']) <= set(observations[observation_id]['instrument_ids']):
                _error('Передавать можно данные указанных участников существующего наблюдения', transfer_id=transfer['id'])
            observed = observations[observation_id]
            if transfer['deadline_s'] < observed.get('start_s', observed.get('window_s', (0.,))[0]) + observed['duration_s']:
                _error('Срок доставки полного наблюдения раньше его возможного окончания', transfer_id=transfer['id'])
    return {'components': components, 'parents': parents, 'owners': owners}


def system_product(name, definition):
    """Создать обычный MSB DataProduct после проверки состава, не запуская опыт."""
    validate_system(definition)
    return DataProduct(name=name, format_id=SYSTEM_FORMAT, data=deepcopy(definition), data_schema=system_schema(),
                       provenance={'input_form': 'experiment_system'})


def _system_data(product):
    if not isinstance(product, DataProduct) or product.format_id != SYSTEM_FORMAT:
        _error('Нужно сохранённое описание состава эксперимента')
    return deepcopy(product.data)


def read_system(product):
    """Прочитать собственный формат по схеме установленного модуля."""
    value = _system_data(product)
    validate_system(value)
    return value


def system_view(value):
    """Состав и общие носители; результат не является допуском исполнения."""
    index = validate_system(value)
    usage = {identity: {'observations': [], 'transmissions': [], 'receptions': []}
             for identity in dict.fromkeys(index['owners'].values())}
    for observation in value['observations']:
        for host in {index['owners'][instrument] for instrument in observation['instrument_ids']}:
            usage[host]['observations'].append(observation['id'])
    connections = {row['id']: row for row in value['connections']}
    for transfer in value['transfers']:
        line = connections[transfer['connection_id']]
        usage[index['owners'][line['transmitter_id']]]['transmissions'].append(transfer['id'])
        usage[index['owners'][line['receiver_id']]]['receptions'].append(transfer['id'])
    return {'schema_version': 'experiment-system-view-1.0', 'system_id': value['system_id'],
            'structure_valid': True, 'execution_checked': False, 'owners': index['owners'], 'usage': usage,
            'scope': 'Состав, размещение и ссылки. Динамика, радиовидимость и научные данные не рассчитаны.'}
