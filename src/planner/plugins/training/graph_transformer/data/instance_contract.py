"""Сохранённое задание, порядок целей и версии поставщиков обучения."""

from copy import deepcopy

from planner.errors import PlannerError
from planner.plugins.training.core.storage import read_json
from planner.ports.schema import packaged_validator, validate_record
from planner.plugins.training.graph_transformer.environment.registry import check_plan, training_domain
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
    semantic = deepcopy(intent) if isinstance(intent, dict) else intent.to_dict()
    for key in ("name", "seed", "provenance", "payload_refs", "initial_schedule", "decisions"):
        semantic.pop(key, None)
    snapshot = semantic['snapshot']
    for key in ("name", "seed", "provenance", "payload_refs"):
        snapshot.pop(key, None)
    for key in ("name", "outer", "scheduler", "provenance", "payload_refs"):
        snapshot["profile"].pop(key, None)
    for key in ("outer", "scheduler"):
        snapshot["profile"].get("config", {}).pop(key, None)
    for key in ("gds", "learned_scheduler", "learned_outer", "max_gds_grid_cells", "suitability_time_scale_s", "description"):
        snapshot["config"].pop(key, None)
    snapshot["config"].get("transition", {}).pop("max_native_evaluations", None)
    for key in ("name", "provenance", "payload_refs"):
        semantic["goals"].pop(key, None)
    return digest({"schema": "planner-physical-instance-2", "intent": semantic})


def _model_versions(profiles, inputs, adapter):
    """Версии L2 и L3 связывают единственный паспорт движка с его входами и адаптером."""
    adapter_hash = digest(adapter)
    return {'model_schema': '1.0', 'graph_schema': FEATURE_SCHEMA,
            **{field: 'sha256:' + digest([profiles[kind], inputs[kind], adapter_hash])
               for field, kind in (('constraint_model', 'scheduler'), ('resource_model', 'twin'))}}


def adapter_metadata(adapter):
    """Record the same adapter inputs for training examples and teacher calls."""
    from planner.runtime.engines.implementation import implementation_manifest
    return {'version': adapter.VERSION, 'implementation': implementation_manifest(type(adapter)),
            'inputs': adapter.provenance_inputs() if hasattr(adapter, 'provenance_inputs') else {}}


def build_instance(planner, intent, *, instance_id, family_id, split, sampled_parameters=(), passports=None):
    """Один полный input blob; общие поля и physical projections имеют одни источники."""
    adapter = training_domain(intent.snapshot.domain, plugins=planner.registry.application_plugins())
    serialized = intent.to_dict()
    roles = tuple((kind, name) for kind in ('scheduler', 'twin', 'observation', 'science')
                  if (name := getattr(intent.snapshot.profile, kind)))
    key = (intent.snapshot.domain, roles)
    if passports is None:
        passports = {}
    if key not in passports:
        engines = {kind: planner.registry.resolve(kind, intent.snapshot) for kind, _ in roles}
        profiles = {kind: engine.spec.to_dict() for kind, engine in engines.items()}
        inputs = {kind: engine.provenance_inputs() if hasattr(engine, 'provenance_inputs') else {}
                  for kind, engine in engines.items() if kind in ('scheduler', 'twin')}
        if len(inputs) != 2:
            raise PlannerError('TRAINING_INSTANCE_INVALID', 'Укажите движки scheduler и twin для учебной задачи')
        adapter_record = adapter_metadata(adapter)
        passports[key] = {'training_adapter': adapter_record, 'model_inputs': inputs, 'engine_profiles': profiles,
                          'domain_versions': _model_versions(profiles, inputs, adapter_record)}
    record = {'schema_version': 'planner-training-instance-1.0', 'instance_id': instance_id,
              'instance_family_id': family_id, 'split': split,
              'intent': serialized, 'graph': adapter.build_graph(intent),
              'physical_identity': physical_identity(serialized), 'physical_identity_version': 'planner-physical-instance-2',
              'sampled_parameters': list(sampled_parameters),
              **deepcopy(passports[key])}
    # Никаких общих изменяемых объектов с template, registry или паспортным cache.
    return validate_instance(record)


def validate_instance(value, *, dataset=False):
    """Проверить значения/версии по сохранённому входу, без текущих L2/L3 providers."""
    validate_record(value, packaged_validator('planner.domain.data', 'training-instance-1.0'),
        code='1540_TRAINING_INSTANCE_INVALID', invalid_json='Planning instance должен быть конечным JSON',
        invalid_schema='Неполный канонический instance; пересоздайте входы dataset')
    intent = value['intent']
    domain = intent['snapshot']['domain']
    names = [item['name'] for item in intent['snapshot']['config'].get('objectives', [])]
    if len(names) != len(set(names)):
        raise PlannerError('TRAINING_INSTANCE_INVALID', 'Повтор objective name делает публичный вектор неоднозначным')
    if value['physical_identity'] != physical_identity(intent):
        raise PlannerError('TRAINING_INSTANCE_INVALID', 'Физический вход задачи изменился')
    selected = {kind for kind in ('scheduler', 'twin', 'observation', 'science') if intent['snapshot']['profile'].get(kind)}
    if set(value['engine_profiles']) != selected:
        raise PlannerError('DATASET_SOURCE_METADATA_MISSING' if dataset else 'TRAINING_INSTANCE_INVALID',
                           'Неполные сохранённые профили L2–L4')
    for kind, engine in value['engine_profiles'].items():
        if (not isinstance(engine, dict) or engine.get('kind') != kind
                or engine.get('name') != intent['snapshot']['profile'][kind]
                or not isinstance(engine.get('domains'), list) or domain not in engine['domains']
                or any(not isinstance(engine.get(key), str) or not engine[key]
                       for key in ('plugin_version', 'implementation_digest', 'contract_version'))):
            raise PlannerError('DATASET_SOURCE_METADATA_INVALID' if dataset else 'TRAINING_INSTANCE_INVALID',
                               'Описание движка L2–L4 неполно или не соответствует варианту')
    require_graph_schema(value['graph'])
    goals = intent['goals']['items']
    if (value['graph']['domain'] != domain or set(value['graph']['goal_ids']) != goals.keys()
            or any(goals[name]['name'] != name for name in goals)):
        raise PlannerError('TRAINING_INSTANCE_INVALID', 'Graph не соответствует варианту или порядку целей')
    if value['domain_versions'] != _model_versions(value['engine_profiles'], value['model_inputs'], value['training_adapter']):
        raise PlannerError('TRAINING_INSTANCE_INVALID', 'Версия модели противоречит сохранённым входам и профилю')
    return value


def read_instance(planner, reference):
    """CAS подтверждает байты; контракт проверяет смысл полей до L2/L3/обучения."""
    return validate_instance(read_json(planner, reference))


def restore_intent(instance):
    """Восстановить порядок целей независимо от сортировки ключей JSON хранилищем."""
    from planner.domain import ExperimentIntent
    validate_instance(instance)
    value = deepcopy(instance['intent'])
    value['goals']['items'] = {name: value['goals']['items'][name] for name in instance['graph']['goal_ids']}
    return ExperimentIntent.from_dict(value)


def restore_plan(planner, record):
    """Собрать plan из одного общего instance; status не удостоверяется сохранённым JSON."""
    from planner.domain import Action, ObservationGoal, ScheduleCandidate
    instance = read_json(planner, record['instance_ref'])
    intent = restore_intent(instance)
    from planner.domain.block_decisions import prepare_block_candidate
    intent, rejected = prepare_block_candidate(intent)
    goals = type(intent.goals).from_dict(intent.goals.to_dict())
    for data in record.get("extra_goals", []):
        goals.add(ObservationGoal.from_dict(data))
    plan = ScheduleCandidate(name="dataset-" + record["plan_id"][:20], snapshot=intent.snapshot.clone(), goals=goals,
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
