"""Training §44: streaming CAS журнал каждого вложенного L3/L4 исполнения.

Здесь нет сценарных ветвей: native артефакты сохраняет учебный адаптер прибора.
В памяти остаются паспорт текущего вызова и ссылки, не массивы всех реализаций.
"""

import os
import tempfile
from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path
from uuid import uuid4

from mission_planner.domain import ScheduleCandidate, ScienceEvaluation, SyntheticDataset, TwinRunResult
from mission_planner.domain.plans import schedule_hash
from mission_planner.errors import PlannerError
from mission_planner.plugins.training.core.storage import iter_records, publish_json, read_json
from mission_planner.plugins.training.graph_transformer.environment.registry import training_domain
from mission_planner.plugins.training.graph_transformer.metrics.rollout_provenance import (
    invoke,
    passport,
    prepared,
    unchanged,
)
from mission_planner.storage.local_project_store import digest, json_bytes
from mission_planner.storage.payloads import externalize


class RolloutRecord:
    """Одно номинальное, возмущённое или эталонное исполнение; L4 необязателен."""

    def __init__(self, owner, schedule, seed, context):
        self.owner, self.scenario, self.seed = owner, schedule.scenario, seed
        self.reference = None
        self.adapter = training_domain(self.scenario.scenario, plugins=owner.planner.registry.application_plugins())
        if owner.version_gate is not None:
            owner.version_gate.adapter(self.scenario.scenario, self.adapter)
        plan_ref = owner.publish('assessment-plan', schedule)
        self.value = {'schema': 'training-assessment-rollout-1.0', 'rollout_id': uuid4().hex,
            'source': deepcopy(owner.source), 'context': deepcopy(context),
            'provenance': {'instance_hash': owner.source['instance_hash'], 'instance_ref': owner.source['instance_ref'],
                'plan_hash': schedule_hash(schedule), 'plan_ref': plan_ref, 'seed': seed,
                'sampled_parameters': deepcopy(context.get('changes', [])),
                'training_adapter': passport(self.adapter), 'runtime_engines': {}},
            'status': 'not_started', 'simulation_success': None, 'science_summary': None,
            'inputs': {'twin': plan_ref}, 'outputs': {}}

    def call(self, engine, method, *args, **kwargs):
        """Сохранить полученный результат до следующего тяжёлого вызова."""
        contracts = {'simulate_nominal': ('twin', TwinRunResult), 'generate': ('observation', SyntheticDataset),
                     'infer': ('science', ScienceEvaluation)}
        kind, expected = contracts[method]
        if self.owner.version_gate is not None:
            self.owner.version_gate.engine(engine)
        engines = self.value['provenance']['runtime_engines']
        if kind in engines or engine.spec.kind != kind:
            raise PlannerError('ROLLOUT_CONTRACT_INVALID', 'Один scope содержит по одному вызову L3/observation/science')
        if kind in ('twin', 'observation'):
            actual_seed = kwargs.get('seed', args[1] if len(args) > 1 else None)
            if type(actual_seed) is not int or actual_seed != self.seed:
                raise PlannerError('ROLLOUT_CONTRACT_INVALID', 'Вызов требует явный seed, совпадающий с паспортом')
        if kind == 'twin':
            if schedule_hash(args[0]) != self.value['provenance']['plan_hash']:
                raise PlannerError('ROLLOUT_CONTRACT_INVALID', 'Вызван другой входной план')
        else:
            source_kind = 'twin' if kind == 'observation' else 'observation'
            if source_kind not in self.value['outputs']:
                raise PlannerError('ROLLOUT_CONTRACT_INVALID', 'Нет предшествующего результата данного rollout')
            self.value['inputs'][kind] = self.owner.publish('assessment-' + source_kind, args[0])
        engines[kind] = prepared(engine, self.scenario)
        engines[kind]['options'] = deepcopy(kwargs)
        self.value['status'] = 'running'
        self.owner.control.check()
        try:
            result = invoke(engine, engines[kind], method, *args, scenario=self.scenario, **kwargs)
            self.owner.control.check()
        except BaseException:
            retain = getattr(self.adapter, 'retain_rollout_failure', None)
            if kind == 'twin' and retain is not None:
                retain(self.owner.planner, engine, self.value)
            raise
        if not isinstance(result, expected):
            raise PlannerError('ROLLOUT_CONTRACT_INVALID', 'Исполнитель вернул неверный тип', method=method)
        if kind == 'twin':
            if schedule_hash(result.schedule) != self.value['provenance']['plan_hash']:
                raise PlannerError('ROLLOUT_CONTRACT_INVALID', 'Исполнение относится к другому плану')
            self.value['simulation_success'] = result.success
            from mission_planner.plugins.training.graph_transformer.metrics.physical_labels import capture
            try:
                self.value['physical_label_sources'] = capture(result)
            except PlannerError as error:
                raise PlannerError('ROLLOUT_CONTRACT_INVALID', 'Неверный источник физической метки',
                                   cause=error.code) from error
            self.value['provenance']['execution'] = result.to_dict()['provenance']
            retain = getattr(self.adapter, 'retain_rollout_outputs', None)
            if retain is not None:
                retain(self.owner.planner, result, self.value, retain_raw=self.owner.retain_raw(self.seed, result.success))
        try:
            from mission_planner.plugins.training.graph_transformer.metrics.science_labels import (
                summarize,
                validate_dataset,
            )
            if kind == 'observation':
                validate_dataset(result, args[0].schedule)
            elif kind == 'science':
                if (args[0].schedule_hash != self.value['provenance']['plan_hash']
                        or digest(args[0].scenario.to_dict()) != digest(self.scenario.to_dict())):
                    raise PlannerError('ROLLOUT_CONTRACT_INVALID', 'Inference изменил идентичность входных наблюдений')
                _, self.value['science_summary'] = summarize(self.owner.planner, args[0], result,
                    dataset_reference=self.value['inputs']['science'])
        except PlannerError as error:
            # Assessment не должен учитывать ошибку источника как sampled отказ.
            if error.code.startswith('LABEL_SOURCE_') or error.code == 'TRAINING_SCIENCE_INVALID':
                raise PlannerError('ROLLOUT_CONTRACT_INVALID', 'Неверный контракт научных меток',
                                   cause=error.code, details=error.details) from error
            raise
        self.value['outputs'][kind] = (self.value['science_summary']['artifacts']['science_evaluation']
                                      if kind == 'science' else self.owner.publish('assessment-' + kind, result))
        unchanged(self.adapter, self.value['provenance']['training_adapter'])
        return result


class RolloutRecorder:
    """Один последовательный индекс на assessment; разные workers не делят файл."""

    def __init__(self, planner, source, control, *, split, diagnostic_every=0, version_gate=None):
        self.planner, self.source, self.control = planner, source, control
        self.version_gate = version_gate
        self.split, self.diagnostic_every = split, diagnostic_every
        self.reference, self.count, self.twin_calls, self.stream, self.path = None, 0, 0, None, None

    def publish(self, role, value):
        saved = externalize(value, self.planner.artifact_store, self.planner.project.name, threshold_bytes=0)
        return publish_json(self.planner, role, saved.to_dict()).to_dict()

    def retain_raw(self, seed, success):
        return self.split in ('test', 'ood_test') or not success or (
            self.diagnostic_every > 0 and seed % self.diagnostic_every == 0)

    def __enter__(self):
        descriptor, name = tempfile.mkstemp(prefix='assessment-rollouts-', suffix='.jsonl', dir=self.planner.run_directory)
        self.path, self.stream = Path(name), os.fdopen(descriptor, 'wb')
        return self

    def __exit__(self, *exception):
        try:
            self.stream.flush()
            os.fsync(self.stream.fileno())
            self.stream.close()
            self.reference = self.planner.artifact_store.put_artifact_file(
                self.planner.project.name, self.path, role='assessment-rollouts').to_dict()
        finally:
            self.stream.close()
            self.path.unlink(missing_ok=True)

    @contextmanager
    def open(self, schedule, seed, context):
        record = RolloutRecord(self, schedule, seed, context)
        try:
            yield record
        except BaseException as error:
            record.value.update(status='error', error={'type': type(error).__name__, 'code': getattr(error, 'code', None),
                                                       'message': str(error)})
            raise
        else:
            record.value['status'] = ('complete' if record.value['simulation_success'] else 'simulation_failure')
        finally:
            record.reference = publish_json(self.planner, 'assessment-rollout', record.value).to_dict()
            self.stream.write(json_bytes({'reference': record.reference}) + b'\n')
            self.count += 1
            if record.value['provenance']['runtime_engines'].get('twin', {}).get('call_status') in ('returned', 'raised'):
                self.twin_calls += 1


def reusable_rollouts(planner, registry, index_ref, *, version_gate=None):
    """Кэш assessment учитывает внешние файлы каждого возмущённого входа."""
    for row in iter_records(planner, index_ref):
        saved = read_json(planner, row['reference'])
        metadata = saved['provenance']
        plan = ScheduleCandidate.from_dict(read_json(planner, metadata['plan_ref']))
        adapter = training_domain(plan.scenario.scenario, plugins=planner.registry.application_plugins())
        if version_gate is not None:
            version_gate.adapter(plan.scenario.scenario, adapter)
        if passport(adapter) != metadata['training_adapter']:
            return False
        for kind, call in metadata['runtime_engines'].items():
            if version_gate is not None:
                version_gate.engine(registry.resolve(kind, plan.scenario))
            if passport(registry.resolve(kind, plan.scenario), plan.scenario) != call['passport']:
                return False
    return True
