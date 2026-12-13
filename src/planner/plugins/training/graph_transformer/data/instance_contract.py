"""Training §10: канонический физический вход и проверяемые проекции intent.

Bindings — декларативные пути к сохранённым значениям. Проверка старого входа
не загружает текущий физический плагин и не приписывает ему новую версию модели.
"""

from copy import deepcopy

from planner.errors import PlannerError
from planner.ports.schema import packaged_validator, validate_record
from planner.plugins.training.graph_transformer.model.graph import (
    FEATURE_SCHEMA,
    require_graph_schema,
)
from planner.storage.local_project_store import digest


def physical_identity(intent):
    """Физическая задача без выбора L1/L2, бюджета поиска и начального приближения.

Это дополнительная проверка точных дубликатов, не статистическое доказательство
независимости families. Физические L3/L4 engines, epoch, noise models, targets,
constraints и единицы сохраняются. Семантически переименованные goal/source ID
автоматически не отождествляются: происхождение family задаёт генератор.
"""
    semantic = intent.to_dict()
    for key in ("name", "seed", "provenance", "payload_refs", "initial_schedule", "decisions"):
        semantic.pop(key, None)
    scenario = semantic["scenario"]
    for key in ("name", "seed", "provenance", "payload_refs"):
        scenario.pop(key, None)
    for key in ("name", "outer", "scheduler", "provenance", "payload_refs"):
        scenario["profile"].pop(key, None)
    for key in ("outer", "scheduler"):
        scenario["profile"].get("config", {}).pop(key, None)
    for key in ("gds", "learned_scheduler", "learned_outer", "max_gds_grid_cells", "suitability_time_scale_s", "description"):
        scenario["config"].pop(key, None)
    scenario["config"].get("transition", {}).pop("max_native_evaluations", None)
    for key in ("name", "provenance", "payload_refs"):
        semantic["goals"].pop(key, None)
    return digest({"schema": "planner-physical-instance-2", "intent": semantic})


def selected_engine_profiles(planner, scenario):
    """Зафиксировать выбранные L3/L4 при создании instance, не исполняя их."""
    return {kind: planner.registry.resolve(kind, scenario).spec.to_dict()
            for kind in ("twin", "observation", "science") if getattr(scenario.profile, kind)}


def adapter_metadata(adapter):
    """Record the same adapter inputs for training examples and teacher calls."""
    from planner.runtime.engines.implementation import implementation_manifest
    return {'version': adapter.VERSION, 'implementation': implementation_manifest(type(adapter)),
            'inputs': adapter.provenance_inputs() if hasattr(adapter, 'provenance_inputs') else {}}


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
    adapter_record = adapter_metadata(adapter)
    adapter_digest = digest(adapter_record)
    models = {}
    for field, kind in (('constraint_model', 'scheduler'), ('resource_model', 'twin')):
        engine = planner.registry.resolve(kind, intent.scenario)
        models[field] = {'engine': engine.spec.to_dict(), 'training_adapter_sha256': adapter_digest,
                         'inputs': engine.provenance_inputs() if hasattr(engine, 'provenance_inputs') else {},
                         'selection': 'configured'}
    return adapter_record, models


def build_instance(planner, intent, *, instance_id, family_id, split, sampled_parameters=(), passports=None):
    """Один полный input blob; общие поля и physical projections имеют одни источники."""
    from planner.plugins.training.graph_transformer.environment.registry import (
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


def validate_instance(value, *, dataset=False):
    """Проверить значения/версии по сохранённому входу, без текущих L2/L3 providers."""
    validate_record(value, packaged_validator(__package__, 'training-instance-1.0'),
        code='1540_TRAINING_INSTANCE_INVALID', invalid_json='Planning instance должен быть конечным JSON',
        invalid_schema='Неполный канонический instance; пересоздайте входы dataset')
    intent = value['intent']
    if value['scenario_type'] != intent['scenario']['scenario'] or value['seed'] != intent['seed']:
        raise PlannerError('TRAINING_INSTANCE_INVALID', 'Тип сценария/seed не соответствует исходной задаче')
    selected = {kind for kind in ('twin', 'observation', 'science') if intent['scenario']['profile'].get(kind)}
    if set(value['engine_profiles']) != selected:
        raise PlannerError('DATASET_SOURCE_METADATA_MISSING' if dataset else 'TRAINING_INSTANCE_INVALID',
                           'Неполные сохранённые профили L3/L4')
    for kind, engine in value['engine_profiles'].items():
        if (not isinstance(engine, dict) or engine.get('kind') != kind
                or engine.get('plugin_id') != intent['scenario']['profile'][kind]
                or not isinstance(engine.get('scenarios'), list) or value['scenario_type'] not in engine['scenarios']
                or any(not isinstance(engine.get(key), str) or not engine[key]
                       for key in ('plugin_version', 'implementation_digest', 'contract_version'))):
            raise PlannerError('DATASET_SOURCE_METADATA_INVALID' if dataset else 'TRAINING_INSTANCE_INVALID',
                               'Описание движка L3 или L4 неполно или не соответствует сценарию')
    for field, expected in {**planning_fields(intent, goal_order=value['graph']['goal_ids'], copy_values=False),
                            **project_inputs(intent, value['input_bindings'], copy_values=False)}.items():
        if value[field] != expected:
            raise PlannerError('TRAINING_INSTANCE_INVALID', 'Каноническое поле отличается от исходных данных', field=field)
    adapter_digest = digest(value['training_adapter'])
    require_graph_schema(value['graph'])
    if value['graph']['scenario'] != value['scenario_type'] or value['graph']['goal_ids'] != [goal['name'] for goal in value['goals']]:
        raise PlannerError('TRAINING_INSTANCE_INVALID', 'Graph не соответствует сценарию или порядку целей')
    for field, kind in (('constraint_model', 'scheduler'), ('resource_model', 'twin')):
        saved = value['model_bindings'][field]
        engine = saved['engine']
        if (engine['kind'] != kind or engine['plugin_id'] != intent['scenario']['profile'][kind]
                or value['scenario_type'] not in engine['scenarios']
                or saved['training_adapter_sha256'] != adapter_digest
                or value['domain_versions'][field] != 'sha256:' + digest(saved)):
            raise PlannerError('TRAINING_INSTANCE_INVALID', 'Версия модели противоречит сохранённому профилю', field=field)
        if kind == 'twin' and engine != value['engine_profiles']['twin']:
            raise PlannerError('TRAINING_INSTANCE_INVALID', 'Паспорта ресурсной модели и L3 противоречат друг другу')
    return value


def read_instance(planner, reference):
    """CAS подтверждает байты; контракт проверяет смысл полей до L2/L3/обучения."""
    from planner.plugins.training.core.storage import read_json
    return validate_instance(read_json(planner, reference))


def restore_intent(instance):
    """Восстановить порядок целей независимо от сортировки ключей JSON хранилищем."""
    from planner.domain import ExperimentIntent
    validate_instance(instance)
    value = deepcopy(instance['intent'])
    value['goals']['items'] = {goal['name']: deepcopy(goal) for goal in instance['goals']}
    return ExperimentIntent.from_dict(value)


def restore_plan(planner, record):
    """Собрать plan из одного общего instance; status не удостоверяется сохранённым JSON."""
    from planner.domain import Action, ObservationGoal, ScheduleCandidate
    from planner.plugins.training.graph_transformer.environment.teachers import check_plan
    instance = read_instance(planner, record['instance_ref'])
    intent = restore_intent(instance)
    from planner.domain.block_decisions import prepare_block_candidate
    intent, rejected = prepare_block_candidate(intent)
    goals = type(intent.goals).from_dict(intent.goals.to_dict())
    for data in record.get("extra_goals", []):
        goals.add(ObservationGoal.from_dict(data))
    plan = ScheduleCandidate(name="dataset-" + record["plan_id"][:20], scenario=intent.scenario.clone(), goals=goals,
                             blocks=[block.clone() for block in intent.blocks],
                             actions=[Action.from_dict(a) for a in record["actions"]], diagnostics=record.get("diagnostics", {}))
    checked = check_plan(planner, plan)
    if rejected is not None:
        # Отрицательный teacher record остаётся записью с исходными действиями;
        # невозможное решение L1 не исчезает при последующем структурном check.
        checked.status, checked.checked_hash = 'INFEASIBLE', None
        checked.violations.extend(v.clone() for v in rejected.violations)
        checked.diagnostics.update(rejected.diagnostics)
    return instance, intent, checked
