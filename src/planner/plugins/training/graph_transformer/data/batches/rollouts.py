"""Training: независимые MSB стадии L3 и L4 с immutable результатом между ними.

Прибор выбирается установленными plugins проекта. В памяти находятся только
активные исполнения; телеметрия сохраняется один раз в CAS и читается для L4.
Предметная подготовка native модели принадлежит учебному адаптеру прибора.
"""

from contextlib import nullcontext
from itertools import islice
import json
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor

from planner.runtime.provenance import software_manifest
from planner.runtime.registry import registry_scope
from planner.domain import TwinRunResult
from planner.domain.plans import schedule_hash
from planner.errors import PlannerError
from planner.plugins.training.core import control_progress
from planner.plugins.training.core.storage import (
    by_role,
    iter_records,
    publish_json,
    publish_plans,
    read_json,
    require_storage,
)
from planner.plugins.training.graph_transformer.data.instance_contract import restore_plan
from planner.plugins.training.graph_transformer.metrics.rollout_provenance import (
    PROVENANCE_ERRORS,
    invoke,
    passport,
    prepared,
    unchanged,
)
from planner.storage.local_project_store import atomic_json, digest
from planner.storage.payloads import externalize, hydrate


_LABEL_ERRORS = ('LABEL_', 'PHYSICAL_LABEL_', 'SCIENCE_LABEL_', 'PROPELLANT_SOURCE_REQUIRED')


def _evaluation_error(error, engines):
    """Keep the original APS status or identify the failed external call."""
    if isinstance(error, PlannerError):
        return str(error)
    for name, code in (('twin', '2201_TRAINING_TWIN_FAILED'), ('observation', '2200_TRAINING_OBSERVATION_FAILED'),
                       ('science', '2198_TRAINING_INFERENCE_FAILED')):
        if engines.get(name, {}).get('call_status') == 'raised':
            return str(PlannerError(code, str(error)))
    return str(PlannerError('TRAINING_LABEL_FAILED', str(error)))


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


def _records(planner, teachers, workers, stage, process, control):
    """Не более 2×workers futures; результаты потребляются в исходном порядке."""
    source = iter(iter_records(planner, by_role(teachers, 'plans-index')))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        pending, completed = deque(), 0
        try:
            pending.extend(pool.submit(process, row) for row in islice(source, 2 * workers) if row is not None)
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


class _Batch(BatchControl):
    """Один набор версий и общий сигнал остановки на стадию L3 или L4."""

    def __init__(self, planner, teachers, workers, section):
        from planner.plugins.training.graph_transformer.data.version_policy import VersionGate
        super().__init__(planner)
        self.teachers, self.workers = teachers, workers
        self.directory = planner.run_directory / f'{section}-checkpoints'
        self.directory.mkdir(exist_ok=True)
        self.versions = software_manifest(planner=planner)
        self.gate = VersionGate(teachers.configuration.get('version_policy'), self.versions)

    def checkpoint(self, row, stage, engines, **inputs):
        key = digest({'stage': stage, 'plan': row['reference'], 'engines': engines,
                      'versions': self.versions, 'version_policy': self.gate.policy, **inputs})
        return self.directory / f'{key}.json'

    def run(self, stage, name, configuration, evaluate, *, enabled=True):
        def process(row):
            if not enabled or not row.get('simulate'):
                return row
            self.check()
            record = read_json(self.planner, row['reference'])
            instance, intent, schedule = restore_plan(self.planner, record)
            if (any(row[key] != record[key] for key in ('plan_id', 'instance_id', 'family_id', 'split'))
                    or row['instance_id'] != instance['instance_id'] or row['family_id'] != instance['instance_family_id']
                    or row['split'] != instance['split']):
                raise PlannerError('TRAINING_EXECUTION_INVALID', 'Индекс и план относятся к разным входам или разделам')
            adapter = self.gate.domain(self.planner, intent.snapshot.domain)
            return evaluate(row, record, instance, intent, schedule, adapter)

        rows = _records(self.planner, self.teachers, self.workers, stage, process, self)
        return publish_plans(self.planner, name, rows, self.teachers.instances_ref,
                             self.teachers.configuration | configuration, {'versions': self.versions})


def simulate_batch(planner, teachers, *, workers=1, diagnostic_every=0):
    """Только L3: сохранить labels и полное исполнение для последующего L4."""
    from planner.plugins.training.graph_transformer.model.graph import prefix_state
    require_storage(planner)
    _workers(workers)
    if type(diagnostic_every) is not int or diagnostic_every < 0:
        raise PlannerError('SIMULATION_BUDGET_INVALID', 'diagnostic_every должен быть неотрицательным целым')
    control = _Batch(planner, teachers, workers, 'simulation')
    versions, gate, validations = control.versions, control.gate, ValidationCache()

    def evaluate(row, record, instance, intent, schedule, adapter):
        """Один episode, без изменения MSB project graph в worker threads."""
        adapter_version = passport(adapter)
        with _registry(planner) if schedule.status == 'FEASIBLE' else nullcontext() as registry:
            twin = registry.resolve('twin', intent.snapshot) if registry is not None else None
            if twin is not None:
                gate.engine(twin)
            engines = {'twin': prepared(twin, intent.snapshot)} if twin is not None else {}
            cached = control.checkpoint(row, 'training-l3-4', engines, adapter=adapter_version, diagnostic_every=diagnostic_every)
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
                        execution = invoke(twin, engines['twin'], 'simulate_nominal', schedule, record['seed'], snapshot=intent.snapshot)
                    finally:
                        if (intent.fingerprint() != input_fingerprint
                                or schedule_hash(schedule) != label['provenance']['plan_hash']):
                            raise PlannerError('PROVENANCE_INPUT_CHANGED', 'L3 или его подготовка изменили исходный snapshot/план')
                    control.check()
                    if not isinstance(execution, TwinRunResult) or schedule_hash(execution.schedule) != label['provenance']['plan_hash']:
                        raise PlannerError('TRAINING_EXECUTION_INVALID', 'L3 вернул исполнение другого плана или неверный тип')
                    label.update(status='complete' if execution.success else 'simulation_failure', simulation_success=execution.success,
                                 physical_outcome=execution.final_state, violations=[v.to_dict() for v in execution.feedback.violations])
                    from planner.plugins.training.graph_transformer.metrics.physical_labels import capture, retain_execution
                    label['physical_label_sources'] = capture(execution)
                    retain_execution(planner, adapter, execution, label, row['split'], diagnostic_every)
                    goal_ids = set(instance['graph']['goal_ids'])
                    ordered = sorted((a for a in schedule.actions if a.goal_id in goal_ids), key=lambda a: (a.start_s, a.name))
                    plugins = planner.registry.application_plugins()
                    label['state_features'] = [prefix_state(intent, ordered[:index], execution.telemetry, plugins=plugins)
                                               for index in range(len(ordered) + 1)]
                    label['state_goal_ids'] = [action.goal_id for action in ordered]
                    if execution.success:
                        # Engineering criteria use already measured L3, independently
                        # of whether the user's program includes a scientific stage.
                        from planner.domain.mission.objectives import objective_units
                        from planner.operations.workflow import objective_values
                        try:
                            values = objective_values(schedule, None, execution, plugins=plugins,
                                source_kinds={'planning', 'execution', 'telemetry'})
                            if values:
                                units = objective_units(schedule.snapshot)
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
                if isinstance(error, PlannerError) and (error.code in PROVENANCE_ERRORS or error.symbol.startswith(_LABEL_ERRORS)):
                    raise
                label.update(status='evaluation_error', error=_evaluation_error(error, engines))
            unchanged(adapter, adapter_version)
            if twin is not None:
                unchanged(twin, engines['twin']['passport'], intent.snapshot)
        label['evaluation_wall_s'] = time.monotonic() - started
        label['execution_ref'] = execution_ref
        reference = publish_json(planner, 'l3-label', label)
        answer = {**{k: v for k, v in row.items() if k not in ('execution_ref', 'l3_evaluation_ref')},
                  'evaluation_ref': reference.to_dict(), 'execution_ref': execution_ref}
        atomic_json(cached, answer)
        return answer

    return control.run('simulate_training', 'simulated-plans',
                       {'parallel_rollouts': workers, 'diagnostic_every': diagnostic_every}, evaluate)


def run_science_batch(planner, teachers, *, enabled=True, workers=1):
    """L4 из сохранённого L3; изменение научной модели не повторяет номинальный L3."""
    from planner.domain.mission.objectives import objective_units
    from planner.operations.workflow import objective_values
    require_storage(planner)
    _workers(workers)
    if type(enabled) is not bool:
        raise PlannerError('SCIENCE_CONFIG_INVALID', 'enabled должен быть boolean')
    control = _Batch(planner, teachers, workers, 'science')
    versions, gate = control.versions, control.gate

    def evaluate(row, record, instance, intent, schedule, adapter):
        """Читать один execution; labels L3 immutable, результат L4 — новый blob."""
        source_ref = row.get('l3_evaluation_ref', row.get('evaluation_ref'))
        if not source_ref:
            raise PlannerError('TRAINING_EXECUTION_REQUIRED', 'Сначала выполните simulate_training')
        label = read_json(planner, source_ref)
        gate.label(label, intent.snapshot.domain)
        if not row.get('execution_ref'):
            if label['simulation_success'] is None:
                return row  # structural rejection или ошибка до получения исполнения
            raise PlannerError('TRAINING_EXECUTION_REQUIRED', 'Нет сохранённого исполнения L3')
        if label.get('execution_ref') != row['execution_ref']:
            raise PlannerError('TRAINING_EXECUTION_INVALID', 'L3 label и execution reference не совпадают')
        profile = intent.snapshot.profile
        if not profile.observation and not profile.science:
            return row
        if not profile.observation or not profile.science:
            raise PlannerError('TRAINING_SCIENCE_INVALID', 'L4 требует observation и science вместе')
        with _registry(planner) as registry:
            observation = registry.resolve('observation', intent.snapshot)
            science_engine = registry.resolve('science', intent.snapshot)
            for engine in (observation, science_engine):
                gate.engine(engine)
            engines = {'observation': prepared(observation, intent.snapshot), 'science': prepared(science_engine, intent.snapshot)}
            assessment_engines = {}
            if schedule.snapshot.config.get('robustness'):
                for kind in ('scheduler', 'twin'):
                    engine = registry.resolve(kind, intent.snapshot)
                    gate.engine(engine)
                    assessment_engines[kind] = passport(engine, intent.snapshot)
            cached = control.checkpoint(row, 'training-l4-3', engines, execution=row['execution_ref'],
                                        l3_label=source_ref, assessment_engines=assessment_engines)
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
            plan_hash = schedule_hash(schedule)
            if (schedule_hash(saved.schedule) != plan_hash
                    or label['provenance']['plan_hash'] != plan_hash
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
                dataset = invoke(observation, engines['observation'], 'generate', execution, record['seed'], snapshot=intent.snapshot)
                control.check()
                from planner.plugins.training.graph_transformer.metrics.science_labels import (
                    summarize,
                    validate_dataset,
                )
                validate_dataset(dataset, schedule)
                science = invoke(science_engine, engines['science'], 'infer', dataset, snapshot=intent.snapshot)
                control.check()
                validate_dataset(dataset, schedule)
                label['science'], label['science_summary'] = summarize(planner, dataset, science)
                try:
                    robustness = {}
                    if schedule.snapshot.config.get('robustness'):
                        from planner.runtime.fidelity import assess_configuration
                        from planner.plugins.training.graph_transformer.metrics.rollout_records import (
                            RolloutRecorder,
                        )
                        source = {key: label['provenance'][key] for key in ('instance_hash', 'instance_ref', 'plan_hash', 'plan_ref', 'seed', 'sampled_parameters')}
                        recorder = RolloutRecorder(planner, source, control, split=row['split'],
                                                  diagnostic_every=teachers.configuration.get('diagnostic_every', 0), version_gate=gate)
                        try:
                            with recorder:
                                robustness = assess_configuration(schedule, registry, schedule.snapshot.config['robustness'],
                                    control=control.check, rollout_recorder=recorder)
                        finally:
                            label['robustness_rollouts_ref'] = recorder.reference
                        robustness['rollouts_ref'] = recorder.reference
                        robustness['recorded_rollout_count'] = recorder.count
                        robustness.setdefault('twin_calls', recorder.twin_calls)
                        if robustness['twin_calls'] != recorder.twin_calls:
                            raise PlannerError('ROLLOUT_CONTRACT_INVALID', 'Отчёт assessment не соответствует записанным вызовам L3')
                        label['robustness_ref'] = publish_json(planner, 'teacher-robustness', robustness).to_dict()
                        counter = getattr(adapter, 'assessment_native_calls', None)
                        if counter is not None:
                            label['full_native_calls'] += counter(robustness)
                    label['objectives'] = objective_values(schedule, science, execution, robustness, observation=observation,
                                                           plugins=planner.registry.application_plugins())
                    label['objective_units'] = objective_units(schedule.snapshot)
                except PlannerError as error:
                    if error.code in PROVENANCE_ERRORS:
                        raise
                    label['objective_error'] = str(error)
            except Exception as error:
                control.check()
                if isinstance(error, PlannerError) and (error.code in PROVENANCE_ERRORS or
                        error.symbol.startswith(_LABEL_ERRORS) or error.code == '1561_TRAINING_SCIENCE_INVALID'):
                    raise
                label.update(status='evaluation_error', error=_evaluation_error(error, engines))
            unchanged(observation, engines['observation']['passport'], intent.snapshot)
            unchanged(science_engine, engines['science']['passport'], intent.snapshot)
        label['science_wall_s'] = time.monotonic() - started
        label['evaluation_wall_s'] += label['science_wall_s']
        reference = publish_json(planner, 'expensive-label', label)
        answer = {**row, 'l3_evaluation_ref': source_ref, 'evaluation_ref': reference.to_dict()}
        atomic_json(cached, answer)
        return answer

    return control.run('run_science_generator', 'evaluated-plans',
                       {'science': {'enabled': enabled, 'workers': workers}}, evaluate, enabled=enabled)
