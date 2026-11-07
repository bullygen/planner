"""Training §10: канонический физический вход и проверяемые проекции intent.

Bindings — декларативные пути к сохранённым значениям. Проверка старого входа
не загружает текущий физический плагин и не приписывает ему новую версию модели.
"""

import json
from copy import deepcopy
from functools import lru_cache
from importlib.resources import files

from jsonschema import Draft202012Validator

from mission_planner.errors import PlannerError
from mission_planner.plugins.training.graph_transformer.model.graph import (
    FEATURE_SCHEMA,
    require_graph_schema,
)
from mission_planner.storage.local_project_store import digest


def project_inputs(intent, bindings, *, copy_values=True):
    """Прочитать только пути к JSON; ни eval, ни импорт, ни произвольное выполнение."""
    result = {key: {} for key in ('initial_state', 'resources', 'environment')}
    destinations, ancestors = set(), set()
    try:
        for binding in bindings:
            field, path, source = binding['field'], binding['path'], binding['source']
            if (field not in result or not isinstance(path, list) or not path or not isinstance(source, list) or not source
                    or any(not isinstance(key, str) or not key for key in path)
                    or any(type(key) not in (str, int) or key == '' or type(key) is int and key < 0 for key in source)):
                raise ValueError('binding path')
            target = (field, *path)
            if target in destinations or target in ancestors or any(target[:index] in destinations for index in range(1, len(target))):
                raise ValueError('overlapping destination')
            destinations.add(target)
            ancestors.update(target[:index] for index in range(1, len(target)))
            value = intent
            for key in source:
                value = value[key]
            current = result[field]
            for key in path[:-1]:
                current = current.setdefault(key, {})
            current[path[-1]] = deepcopy(value) if copy_values else value
    except (KeyError, IndexError, TypeError, ValueError) as error:
        raise PlannerError('TRAINING_INSTANCE_INVALID', 'Неверная или неоднозначная привязка канонического входа') from error
    return result


def planning_fields(intent, *, goal_order=None, copy_values=True):
    """Общие цели, правила, objectives и locked prefix без предметных ветвлений."""
    config = intent['scenario']['config']
    objectives = config.get('objectives', [])
    names = [item['name'] for item in objectives]
    if len(names) != len(set(names)):
        raise PlannerError('TRAINING_INSTANCE_INVALID', 'Повтор objective name делает публичный вектор неоднозначным')
    locked = config.get('locked_actions', [])
    past = config.get('past_until_s', 0.)
    goals = intent['goals']['items']
    if goal_order is not None and set(goal_order) != set(goals):
        raise PlannerError('TRAINING_INSTANCE_INVALID', 'Graph содержит иной набор целей')
    result = {'goals': [goals[name] for name in (goals if goal_order is None else goal_order)], 'constraints': config.get('constraints', []),
            'objectives': {item['name']: item for item in objectives},
            'locked_plan_prefix': {'actions': locked, 'past_until_s': past} if locked or past else None}
    return deepcopy(result) if copy_values else result


def model_passports(planner, intent, adapter):
    """Выбранные L2/L3 и код проекции; паспорта не утверждают исполнение модели."""
    from mission_planner.app.registry import implementation_manifest
    adapter_record = {'version': adapter.VERSION, 'implementation': implementation_manifest(type(adapter)),
                      'inputs': adapter.provenance_inputs() if hasattr(adapter, 'provenance_inputs') else {}}
    models = {}
    for field, kind in (('constraint_model', 'scheduler'), ('resource_model', 'twin')):
        engine = planner.registry.resolve(kind, intent.scenario)
        models[field] = {'engine': engine.spec.to_dict(), 'training_adapter_sha256': digest(adapter_record),
                         'inputs': engine.provenance_inputs() if hasattr(engine, 'provenance_inputs') else {},
                         'selection': 'configured'}
    return adapter_record, models


def build_instance(planner, intent, *, instance_id, family_id, split, sampled_parameters=(), passports=None):
    """Один полный input blob; общие поля и physical projections имеют одни источники."""
    from mission_planner.plugins.training.graph_transformer.data.manifests import selected_engine_profiles
    from mission_planner.plugins.training.graph_transformer.data.production import physical_identity
    from mission_planner.plugins.training.graph_transformer.environment.registry import (
        planner_plugins,
        training_domain,
    )
    adapter = training_domain(intent.scenario.scenario, plugins=planner_plugins(planner))
    serialized = intent.to_dict()
    bindings = adapter.input_bindings(intent)
    # Остальные настройки сохраняются буквально. Непредусмотренное поле новой
    # модели не теряется при экспорте, и мы не гадаем о его физическом смысле.
    bound_top = {row['source'][2] for row in bindings if len(row['source']) == 3 and row['source'][:2] == ['scenario', 'config']}
    reserved = {'constraints', 'objectives', 'locked_actions', 'past_until_s'} | bound_top
    bindings += [{'field': 'environment', 'path': [key], 'source': ['scenario', key]}
                 for key in ('epoch_utc', 'horizon_s', 'time_quantum_s', 'frame', 'time_scale')]
    bindings += [{'field': 'environment', 'path': ['configuration', key], 'source': ['scenario', 'config', key]}
                 for key in serialized['scenario']['config'] if key not in reserved]
    key = (intent.scenario.scenario, intent.scenario.profile.scheduler, intent.scenario.profile.twin)
    if passports is None or key not in passports:
        metadata = model_passports(planner, intent, adapter)
        if passports is not None:
            passports[key] = metadata
    else:
        metadata = passports[key]
    adapter_record, models = metadata
    record = {'schema_version': 'planner-training-instance-1.0', 'instance_id': instance_id,
              'instance_family_id': family_id, 'scenario_type': intent.scenario.scenario, 'split': split,
              'seed': intent.seed, 'intent': serialized, 'graph': adapter.build_graph(intent),
              'physical_identity': physical_identity(intent), 'physical_identity_version': 'planner-physical-instance-2',
              'sampled_parameters': list(sampled_parameters), 'input_bindings': bindings,
              **project_inputs(serialized, bindings), **planning_fields(serialized),
              'training_adapter': adapter_record, 'model_bindings': models,
              'domain_versions': {'scenario_schema': '1.0', 'graph_schema': FEATURE_SCHEMA,
                                  **{field: 'sha256:' + digest(value) for field, value in models.items()}},
              'engine_profiles': selected_engine_profiles(planner, intent.scenario)}
    # Никаких общих изменяемых объектов с template, registry или паспортным cache.
    return validate_instance(deepcopy(record))


@lru_cache(maxsize=1)
def _validator():
    """Локальная схема поставляется в wheel, сетевых ссылок нет."""
    schema = json.loads(files(__package__).joinpath('schemas/training-instance-1.0.json').read_text())
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


def validate_instance(value):
    """Проверить значения/версии по сохранённому входу, без текущих L2/L3 providers."""
    try:
        for _ in json.JSONEncoder(allow_nan=False).iterencode(value):
            pass
    except (TypeError, ValueError) as error:
        raise PlannerError('TRAINING_INSTANCE_INVALID', 'Planning instance должен быть конечным JSON') from error
    error = next(_validator().iter_errors(value), None)
    if error is not None:
        raise PlannerError('TRAINING_INSTANCE_INVALID', 'Неполный канонический instance; пересоздайте входы dataset',
                           path=list(error.absolute_path))
    intent = value['intent']
    if value['scenario_type'] != intent['scenario']['scenario'] or value['seed'] != intent['seed']:
        raise PlannerError('TRAINING_INSTANCE_INVALID', 'Тип сценария/seed не соответствует исходной задаче')
    selected = {kind for kind in ('twin', 'observation', 'science') if intent['scenario']['profile'].get(kind)}
    if set(value['engine_profiles']) != selected:
        raise PlannerError('TRAINING_INSTANCE_INVALID', 'Неполные сохранённые профили L3/L4')
    for kind, engine in value['engine_profiles'].items():
        if (not isinstance(engine, dict) or engine.get('kind') != kind
                or engine.get('plugin_id') != intent['scenario']['profile'][kind]
                or value['scenario_type'] not in engine.get('scenarios', [])):
            raise PlannerError('TRAINING_INSTANCE_INVALID', 'Сохранённый L3/L4 не соответствует scenario profile')
    for field, expected in {**planning_fields(intent, goal_order=value['graph']['goal_ids'], copy_values=False),
                            **project_inputs(intent, value['input_bindings'], copy_values=False)}.items():
        if value[field] != expected:
            raise PlannerError('TRAINING_INSTANCE_INVALID', 'Каноническое поле отличается от исходных данных', field=field)
    require_graph_schema(value['graph'])
    if value['graph']['scenario'] != value['scenario_type'] or value['graph']['goal_ids'] != [goal['name'] for goal in value['goals']]:
        raise PlannerError('TRAINING_INSTANCE_INVALID', 'Graph не соответствует сценарию или порядку целей')
    for field, kind in (('constraint_model', 'scheduler'), ('resource_model', 'twin')):
        saved = value['model_bindings'][field]
        engine = saved['engine']
        if (engine['kind'] != kind or engine['plugin_id'] != intent['scenario']['profile'][kind]
                or value['scenario_type'] not in engine['scenarios']
                or saved['training_adapter_sha256'] != digest(value['training_adapter'])
                or value['domain_versions'][field] != 'sha256:' + digest(saved)):
            raise PlannerError('TRAINING_INSTANCE_INVALID', 'Версия модели противоречит сохранённому профилю', field=field)
        if kind == 'twin' and engine != value['engine_profiles']['twin']:
            raise PlannerError('TRAINING_INSTANCE_INVALID', 'Паспорта ресурсной модели и L3 противоречат друг другу')
    return value


def read_instance(planner, reference):
    """CAS подтверждает байты; контракт проверяет смысл полей до L2/L3/обучения."""
    from mission_planner.plugins.training.core.storage import read_json
    return validate_instance(read_json(planner, reference))


def restore_intent(instance):
    """Восстановить порядок целей независимо от сортировки ключей JSON хранилищем."""
    from mission_planner.domain import ExperimentIntent
    validate_instance(instance)
    value = deepcopy(instance['intent'])
    value['goals']['items'] = {goal['name']: deepcopy(goal) for goal in instance['goals']}
    return ExperimentIntent.from_dict(value)
