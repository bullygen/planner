"""Training: независимые MSB стадии L3 и L4 с immutable результатом между ними.

Прибор выбирается установленными plugins проекта. В памяти находятся только
активные исполнения; телеметрия сохраняется один раз в CAS и читается для L4.
Предметная подготовка native модели принадлежит учебному адаптеру прибора.
"""

from contextlib import nullcontext
import json
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor

from planner.runtime.provenance import software_manifest
from planner.runtime.registry import registry_scope
from planner.domain import TeacherPlans, TwinRunResult
from planner.domain.plans import schedule_hash
from planner.errors import PlannerError
from planner.plugins.training.core import control_progress
from planner.plugins.training.core.storage import (
    by_role,
    iter_records,
    publish_json,
    publish_records,
    read_json,
    require_storage,
)
from planner.plugins.training.graph_transformer.data.instance_contract import restore_plan
from planner.plugins.training.graph_transformer.environment.registry import training_domain
from planner.plugins.training.graph_transformer.metrics.rollout_provenance import (
    PROVENANCE_ERRORS,
    invoke,
    passport,
    prepared,
    unchanged,
)
from planner.storage.local_project_store import atomic_json, digest
from planner.storage.payloads import externalize, hydrate


class ValidationCache:
    """Один preflight одинакового immutable входа в пределах данной стадии."""

    def __init__(self):
        self.lock, self.values = threading.Lock(), {}

    def get(self, key, create):
        """Не выполнять одинаковую native validation параллельно."""
        with self.lock:
            if key not in self.values:
                self.values[key] = create()
            return self.values[key]


class BatchControl:
    """Сигнал native callbacks и исходное исключение отмены без ложного label."""

    def __init__(self, planner):
        self.planner, self.stopped, self.interruptions = planner, threading.Event(), []

    def cancelled(self):
        """Boolean callback завершает native process до выхода MSB стадии."""
        if self.stopped.is_set():
            return True
        if self.planner.control:
            try:
                self.planner.control()
            except BaseException as error:
                self.interruptions.append(error)
                self.stopped.set()
                return True
        return False

    def check(self):
        """Отмена не публикуется как ошибка физической модели и не кэшируется."""
        if self.cancelled():
            raise self.interruptions[0] if self.interruptions else PlannerError('TRAINING_CANCELLED', 'Расчёт остановлен')


def _workers(value):
    """Бюджет параллельности проверяется до создания executor."""
    if type(value) is not int or not 1 <= value <= 32:
        raise PlannerError('SIMULATION_BUDGET_INVALID', 'Число workers должно быть целым от 1 до 32')


def _registry(planner):
    """Свежие изменяемые engines каждого исполнения из того же набора plugins."""
    return registry_scope(artifact_store=planner.artifact_store, project_id=planner.project.name,
                          plugins=planner.registry.application_plugins())


def _source_plan(planner, row):
    """Индекс, plan и immutable instance должны адресовать одну задачу/split."""
    record = read_json(planner, row['reference'])
    instance, intent, schedule = restore_plan(planner, record)
    if (any(row[key] != record[key] for key in ('plan_id', 'instance_id', 'family_id', 'split'))
            or row['instance_id'] != instance['instance_id'] or row['family_id'] != instance['instance_family_id']
            or row['split'] != instance['split']):
        raise PlannerError('TRAINING_EXECUTION_INVALID', 'Индекс и план относятся к разным входам или разделам')
    return record, instance, intent, schedule


def _records(planner, teachers, workers, stage, process, control):
    """Не более 2×workers futures; результаты потребляются в исходном порядке."""
    source = iter(iter_records(planner, by_role(teachers, 'plans-index')))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        pending, completed = deque(), 0
        try:
            for _ in range(workers * 2):
                row = next(source, None)
                if row is not None:
                    pending.append(pool.submit(process, row))
            while pending:
                value = pending.popleft().result()
                completed += 1
                control_progress(planner, stage=stage, completed=completed)
                yield value
                row = next(source, None)
                if row is not None:
                    pending.append(pool.submit(process, row))
        except BaseException:
            control.stopped.set()
            for future in pending:
                future.cancel()
            raise


def simulate_batch(planner, teachers, *, workers=1, diagnostic_every=0):
    """Только L3: сохранить labels и полное исполнение для последующего L4."""
    from planner.plugins.training.graph_transformer.model.graph import prefix_state
    require_storage(planner)
    _workers(workers)
    if type(diagnostic_every) is not int or diagnostic_every < 0:
        raise PlannerError('SIMULATION_BUDGET_INVALID', 'diagnostic_every должен быть неотрицательным целым')
    directory = planner.run_directory / 'simulation-checkpoints'
    directory.mkdir(exist_ok=True)
    versions, validations, control = software_manifest(planner=planner), ValidationCache(), BatchControl(planner)
    from planner.plugins.training.graph_transformer.data.version_policy import VersionGate
    gate = VersionGate(teachers.configuration.get('version_policy'), versions)

    def evaluate(row):
        """Один episode, без изменения MSB project graph в worker threads."""
        if not row.get('simulate'):
            return row
        control.check()
        record, instance, intent, schedule = _source_plan(planner, row)
        adapter = training_domain(intent.scenario.scenario, plugins=planner.registry.application_plugins())
        adapter_version = passport(adapter)
        gate.adapter(intent.scenario.scenario, adapter)
        with _registry(planner) if schedule.status == 'FEASIBLE' else nullcontext() as registry:
            twin = registry.resolve('twin', intent.scenario) if registry is not None else None
            if twin is not None:
                gate.engine(twin)
            engines = {'twin': prepared(twin, intent.scenario)} if twin is not None else {}
            key = digest({'stage': 'training-l3-4', 'plan': row['reference'], 'adapter': adapter_version,
                          'engines': engines, 'diagnostic_every': diagnostic_every, 'versions': versions, 'version_policy': gate.policy})
            cached = directory / f'{key}.json'
            if cached.is_file():
                return json.loads(cached.read_text())
            label = {'status': 'not_started', 'simulation_success': None, 'science': None, 'objectives': None,
                     'state_features': [], 'physical_outcome': None, 'full_native_calls': 0,
                     'provenance': {'schema': 'training-rollout-provenance-1.0',
                                    'instance_id': row['instance_id'], 'instance_hash': record['instance_ref']['sha256'],
                                    'instance_ref': record['instance_ref'], 'plan_ref': row['reference'],
                                    'plan_record_hash': row['reference']['sha256'], 'plan_hash': schedule_hash(schedule),
                                    'training_adapter': adapter_version, 'runtime_engines': engines,
                                    'version_policy': gate.policy,
                                    'versions': versions, 'seed': record['seed'], 'sampled_parameters': instance['sampled_parameters']}}
            started, execution_ref = time.monotonic(), None
            try:
                if schedule.status != 'FEASIBLE':
                    label.update(status='structural_rejection', violations=[v.to_dict() for v in schedule.violations])
                else:
                    if hasattr(twin, 'cancelled'):
                        twin.cancelled = control.cancelled
                    input_fingerprint = intent.fingerprint()
                    try:
                        prepare = getattr(adapter, 'prepare_rollout', None)
                        if prepare is not None:
                            prepare(planner, twin, intent, validations, label)
                        execution = invoke(twin, engines['twin'], 'simulate_nominal', schedule, record['seed'], scenario=intent.scenario)
                    finally:
                        if (intent.fingerprint() != input_fingerprint
                                or schedule_hash(schedule) != label['provenance']['plan_hash']):
                            raise PlannerError('PROVENANCE_INPUT_CHANGED', 'L3 или его подготовка изменили исходный snapshot/план')
                    control.check()
                    if not isinstance(execution, TwinRunResult) or schedule_hash(execution.schedule) != schedule_hash(schedule):
                        raise PlannerError('TRAINING_EXECUTION_INVALID', 'L3 вернул исполнение другого плана или неверный тип')
                    label.update(status='complete' if execution.success else 'simulation_failure', simulation_success=execution.success,
                                 physical_outcome=execution.final_state, violations=[v.to_dict() for v in execution.feedback.violations])
                    from planner.plugins.training.graph_transformer.metrics.physical_labels import capture
                    label['physical_label_sources'] = capture(execution)
                    label['provenance']['execution'] = execution.to_dict()['provenance']
                    retain_raw = row['split'] in ('test', 'ood_test') or not execution.success or (
                        diagnostic_every > 0 and record['seed'] % diagnostic_every == 0)
                    retain = getattr(adapter, 'retain_rollout_outputs', None)
                    if retain is not None:
                        retain(planner, execution, label, retain_raw=retain_raw)
                    goal_ids = set(instance['graph']['goal_ids'])
                    ordered = sorted((a for a in schedule.actions if a.goal_id in goal_ids), key=lambda a: (a.start_s, a.name))
                    label['state_features'] = [prefix_state(intent, ordered[:index], execution.telemetry,
                        plugins=planner.registry.application_plugins()) for index in range(len(ordered) + 1)]
                    label['state_goal_ids'] = [action.goal_id for action in ordered]
                    if execution.success:
                        # Engineering criteria use already measured L3, independently
                        # of whether the user's program includes a scientific stage.
                        from planner.domain.mission.objectives import objective_units
                        from planner.operations.workflow import objective_values
                        try:
                            values = objective_values(schedule, None, execution,
                                plugins=planner.registry.application_plugins(),
                                source_kinds={'planning', 'execution', 'telemetry'})
                            if values:
                                units = objective_units(schedule.scenario)
                                label['objectives'] = values
                                label['objective_units'] = {name: units[name] for name in values}
                        except PlannerError as error:
                            label['objective_error'] = str(error)
                    # Поля telemetry/resource_profiles всегда отдельно; в index только refs.
                    saved = externalize(execution, planner.artifact_store, planner.project.name, threshold_bytes=0)
                    execution_ref = publish_json(planner, 'training-execution', saved.to_dict()).to_dict()
            except Exception as error:
                retain_failure = getattr(adapter, 'retain_rollout_failure', None)
                if twin is not None and retain_failure is not None:
                    retain_failure(planner, twin, label)
                control.check()
                if isinstance(error, PlannerError) and (error.code in PROVENANCE_ERRORS or error.symbol.startswith('LABEL_SOURCE_')):
                    raise
                label.update(status='evaluation_error', error=str(error))
            unchanged(adapter, adapter_version)
            if twin is not None:
                unchanged(twin, engines['twin']['passport'], intent.scenario)
        label['evaluation_wall_s'] = time.monotonic() - started
        label['execution_ref'] = execution_ref
        reference = publish_json(planner, 'l3-label', label)
        answer = {**{k: v for k, v in row.items() if k not in ('execution_ref', 'l3_evaluation_ref')},
                  'evaluation_ref': reference.to_dict(), 'execution_ref': execution_ref}
        atomic_json(cached, answer)
        return answer

    reference, count = publish_records(planner, 'plans-index', _records(planner, teachers, workers, 'simulate_training', evaluate, control))
    return TeacherPlans(name='simulated-plans', instances_ref=teachers.instances_ref, artifacts=[reference],
                        configuration=teachers.configuration | {'parallel_rollouts': workers, 'diagnostic_every': diagnostic_every},
                        provenance={'plan_count': count, 'versions': versions})


def run_science_batch(planner, teachers, *, enabled=True, workers=1):
    """L4 из сохранённого L3; изменение научной модели не повторяет номинальный L3."""
    from planner.domain.mission.objectives import objective_units
    from planner.operations.workflow import objective_values
    require_storage(planner)
    _workers(workers)
    if type(enabled) is not bool:
        raise PlannerError('SCIENCE_CONFIG_INVALID', 'enabled должен быть boolean')
    directory = planner.run_directory / 'science-checkpoints'
    directory.mkdir(exist_ok=True)
    versions, control = software_manifest(planner=planner), BatchControl(planner)
    from planner.plugins.training.graph_transformer.data.version_policy import VersionGate
    gate = VersionGate(teachers.configuration.get('version_policy'), versions)

    def evaluate(row):
        """Читать один execution; labels L3 immutable, результат L4 — новый blob."""
        if not enabled or not row.get('simulate'):
            return row
        control.check()
        record, _, intent, schedule = _source_plan(planner, row)
        adapter = training_domain(intent.scenario.scenario, plugins=planner.registry.application_plugins())
        gate.adapter(intent.scenario.scenario, adapter)
        source_ref = row.get('l3_evaluation_ref', row.get('evaluation_ref'))
        if not source_ref:
            raise PlannerError('TRAINING_EXECUTION_REQUIRED', 'Сначала выполните simulate_training')
        label = read_json(planner, source_ref)
        gate.label(label, intent.scenario.scenario)
        if not row.get('execution_ref'):
            if label['simulation_success'] is None:
                return row  # structural rejection или ошибка до получения исполнения
            raise PlannerError('TRAINING_EXECUTION_REQUIRED', 'Нет сохранённого исполнения L3')
        if label.get('execution_ref') != row['execution_ref']:
            raise PlannerError('TRAINING_EXECUTION_INVALID', 'L3 label и execution reference не совпадают')
        profile = intent.scenario.profile
        if not profile.observation and not profile.science:
            return row
        if not profile.observation or not profile.science:
            raise PlannerError('TRAINING_SCIENCE_INVALID', 'L4 требует observation и science вместе')
        with _registry(planner) as registry:
            observation = registry.resolve('observation', intent.scenario)
            science_engine = registry.resolve('science', intent.scenario)
            for engine in (observation, science_engine):
                gate.engine(engine)
            engines = {'observation': prepared(observation, intent.scenario), 'science': prepared(science_engine, intent.scenario)}
            assessment_engines = {}
            if schedule.scenario.config.get('robustness'):
                for kind in ('scheduler', 'twin'):
                    engine = registry.resolve(kind, intent.scenario)
                    gate.engine(engine)
                    assessment_engines[kind] = passport(engine, intent.scenario)
            key = digest({'stage': 'training-l4-3', 'plan': row['reference'], 'execution': row['execution_ref'],
                          'l3_label': source_ref, 'versions': versions, 'engines': engines, 'assessment_engines': assessment_engines,
                          'version_policy': gate.policy})
            cached = directory / f'{key}.json'
            if cached.is_file():
                answer = json.loads(cached.read_text())
                from planner.plugins.training.graph_transformer.metrics.rollout_records import (
                    reusable_rollouts,
                )
                old = read_json(planner, answer['evaluation_ref'])
                index_ref = old.get('robustness_rollouts_ref')
                if index_ref is None or reusable_rollouts(planner, registry, index_ref, version_gate=gate):
                    return answer
            saved = TwinRunResult.from_dict(read_json(planner, row['execution_ref']))
            if (schedule_hash(saved.schedule) != schedule_hash(schedule)
                    or label['provenance']['plan_hash'] != schedule_hash(schedule)
                    or label['provenance']['instance_hash'] != record['instance_ref']['sha256']
                    or label['provenance']['instance_id'] != row['instance_id']
                    or label['provenance']['plan_record_hash'] != row['reference']['sha256']
                    or label['provenance']['seed'] != record['seed']
                    or label['simulation_success'] != saved.success):
                raise PlannerError('TRAINING_EXECUTION_INVALID', 'L3 исполнение относится к другому входу, плану или seed')
            execution = hydrate(saved, planner.artifact_store, planner.project.name)
            label['science'], label['objectives'], label['science_summary'] = None, None, None
            label['provenance']['science_versions'] = versions
            label['provenance']['science_version_policy'] = gate.policy
            label['provenance']['runtime_engines'].update(engines)
            started = time.monotonic()
            try:
                for engine in (observation, science_engine):
                    if hasattr(engine, 'cancelled'):
                        engine.cancelled = control.cancelled
                # Частичная неудача L3 тоже может оставить исполненные наблюдения.
                dataset = invoke(observation, engines['observation'], 'generate', execution, record['seed'], scenario=intent.scenario)
                control.check()
                from planner.plugins.training.graph_transformer.metrics.science_labels import (
                    summarize,
                    validate_dataset,
                )
                validate_dataset(dataset, schedule)
                science = invoke(science_engine, engines['science'], 'infer', dataset, scenario=intent.scenario)
                control.check()
                validate_dataset(dataset, schedule)
                label['science'], label['science_summary'] = summarize(planner, dataset, science)
                try:
                    robustness = {}
                    if schedule.scenario.config.get('robustness'):
                        from planner.runtime.fidelity import assess_configuration
                        from planner.plugins.training.graph_transformer.metrics.rollout_records import (
                            RolloutRecorder,
                        )
                        source = {key: label['provenance'][key] for key in ('instance_hash', 'instance_ref', 'plan_hash', 'plan_ref', 'seed', 'sampled_parameters')}
                        recorder = RolloutRecorder(planner, source, control, split=row['split'],
                                                  diagnostic_every=teachers.configuration.get('diagnostic_every', 0), version_gate=gate)
                        try:
                            with recorder:
                                robustness = assess_configuration(schedule, registry, schedule.scenario.config['robustness'],
                                    control=control.check, rollout_recorder=recorder)
                        finally:
                            label['robustness_rollouts_ref'] = recorder.reference
                        robustness['rollouts_ref'] = recorder.reference
                        robustness['recorded_rollout_count'] = recorder.count
                        robustness.setdefault('twin_calls', recorder.twin_calls)
                        if robustness['twin_calls'] != recorder.twin_calls:
                            raise PlannerError('ROLLOUT_CONTRACT_INVALID', 'Отчёт assessment не соответствует записанным вызовам L3')
                        label['robustness_ref'] = publish_json(planner, 'teacher-robustness', robustness).to_dict()
                        adapter = training_domain(intent.scenario.scenario, plugins=planner.registry.application_plugins())
                        counter = getattr(adapter, 'assessment_native_calls', None)
                        if counter is not None:
                            label['full_native_calls'] += counter(robustness)
                    label['objectives'] = objective_values(schedule, science, execution, robustness, observation=observation,
                                                           plugins=planner.registry.application_plugins())
                    label['objective_units'] = objective_units(schedule.scenario)
                except PlannerError as error:
                    if error.code in PROVENANCE_ERRORS:
                        raise
                    label['objective_error'] = str(error)
            except Exception as error:
                control.check()
                if isinstance(error, PlannerError) and (error.code in PROVENANCE_ERRORS or
                        error.symbol.startswith('LABEL_SOURCE_') or error.code == '1561_TRAINING_SCIENCE_INVALID'):
                    raise
                label.update(status='evaluation_error', error=str(error))
            unchanged(observation, engines['observation']['passport'], intent.scenario)
            unchanged(science_engine, engines['science']['passport'], intent.scenario)
        label['science_wall_s'] = time.monotonic() - started
        label['evaluation_wall_s'] += label['science_wall_s']
        reference = publish_json(planner, 'expensive-label', label)
        answer = {**row, 'l3_evaluation_ref': source_ref, 'evaluation_ref': reference.to_dict()}
        atomic_json(cached, answer)
        return answer

    reference, count = publish_records(planner, 'plans-index', _records(planner, teachers, workers, 'run_science_generator', evaluate, control))
    return TeacherPlans(name='evaluated-plans', instances_ref=teachers.instances_ref, artifacts=[reference],
                        configuration=teachers.configuration | {'science': {'enabled': enabled, 'workers': workers}},
                        provenance={'plan_count': count, 'versions': versions})
