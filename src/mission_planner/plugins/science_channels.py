"""Several registered L4 channels over one immutable, already executed L3 result.

Channels select only observation/science engines. They neither change physical
inputs nor repeat simulation, and they retain separate metrics and units.
"""

from copy import deepcopy
from typing import ClassVar

from mission_planner.domain import DataProduct, SyntheticDataset
from mission_planner.domain.plans import schedule_hash
from mission_planner.errors import PlannerError
from mission_planner.plugins.experiment.intent_experiment import science_check
from mission_planner.ports.execution_measurements import measure_engine_calls
from mission_planner.ports.tasks import ScenarioTask
from mission_planner.storage.local_project_store import digest

FORMAT = 'science-channel-result-1.0'


def validate_channels(channels, *, primary=None):
    if not isinstance(channels, list) or not channels:
        raise PlannerError('SCIENCE_CHANNEL_INVALID', 'Нужен непустой список научных каналов')
    names, pairs = set(), set()
    for row in channels:
        if (not isinstance(row, dict) or set(row) != {'channel_id', 'observation', 'science'}
                or any(not isinstance(value, str) or not value.strip() for value in row.values())):
            raise PlannerError('SCIENCE_CHANNEL_INVALID', 'Канал задаётся channel_id и двумя ID установленных L4 движков')
        pair = (row['observation'], row['science'])
        if row['channel_id'] in names or pair in pairs:
            raise PlannerError('SCIENCE_CHANNEL_INVALID', 'Каналы и пары движков не повторяются; повтор реализации не является новым измерением')
        names.add(row['channel_id']); pairs.add(pair)
    if primary is not None and (channels[0]['observation'], channels[0]['science']) != (primary.observation, primary.science):
        raise PlannerError('SCIENCE_CHANNEL_INVALID', 'Первый канал должен совпадать с основным L4 профилем задачи')


def channel_engines(registry, scenario, channels):
    """Resolve all pairs before generating data; no Python entry points from JSON."""
    validate_channels(channels)
    engines = []
    for row in channels:
        selection = scenario.clone()
        selection.profile.observation = row['observation']
        selection.profile.science = row['science']
        engines.append((registry.resolve('observation', selection), registry.resolve('science', selection)))
    return engines


def _check(planner):
    check = planner.control if callable(planner.control) else getattr(planner.control, 'check', None)
    if check is not None:
        check()


def read_channel_result(product):
    if not isinstance(product, DataProduct) or product.format_id != FORMAT:
        raise PlannerError('SCIENCE_CHANNEL_RESULT_INVALID', 'Нужен сохранённый результат научных каналов')
    value = product.to_dict()['data']
    if value.get('schema_version') != FORMAT or product.provenance.get('result_hash') != digest(value):
        raise PlannerError('SCIENCE_CHANNEL_RESULT_CHANGED', 'Отчёт научных каналов изменился после вычисления')
    return value


class AnalyzeExecutionChannels(ScenarioTask):
    """Оценить сохранённое исполнение несколькими L4 моделями без нового L3."""

    TASK = 'analyze_execution_channels'

    @classmethod
    def validate_for_scenario(cls, registry, scenario, attributes):
        """Проверить выбранные L4 до расчёта программы конструктора."""
        if set(attributes) - {'channels','seed'} or 'channels' not in attributes:
            raise PlannerError('SCIENCE_CHANNEL_INVALID', 'Укажите channels и необязательный seed')
        if 'seed' in attributes and (type(attributes['seed']) is not int or attributes['seed'] < 0):
            raise PlannerError('SCIENCE_CHANNEL_INVALID', 'Seed должен быть неотрицательным целым')
        channel_engines(registry, scenario, attributes['channels'])

    def run_planevaluation(self, obj, attributes):
        """Принять результат общего evaluate непосредственно в следующем шаге pipeline."""
        value = self.planner.materialize(obj)
        if value.twin is None:
            raise PlannerError('SCIENCE_EXECUTION_REQUIRED', 'В оценке нет сохранённого исполнения L3')
        return self.run_twinrunresult(value.twin, attributes)

    def run_twinrunresult(self, obj, attributes):
        if not {'channels'} <= set(attributes) or set(attributes) - {'channels', 'seed'}:
            raise PlannerError('SCIENCE_CHANNEL_INVALID', 'Укажите channels и необязательный seed')
        _check(self.planner)
        execution = self.planner.materialize(obj)
        scene = execution.schedule.scenario
        seed = attributes.get('seed', scene.seed)
        if type(seed) is not int or seed < 0:
            raise PlannerError('SCIENCE_CHANNEL_INVALID', 'Seed должен быть неотрицательным целым')
        channels = attributes['channels']
        engines = channel_engines(self.planner.registry, scene, channels)
        source_hash = execution.fingerprint()
        plan_hash = schedule_hash(execution.schedule)
        rows = []
        for channel, (observer, estimator) in zip(channels, engines, strict=True):
            _check(self.planner)
            with measure_engine_calls() as calls:
                from mission_planner.app.science import run_science
                data = run_science(observer, 'generate', execution, seed=seed)
            if execution.fingerprint() != source_hash:
                raise PlannerError('SCIENCE_SOURCE_MUTATED', 'L4 observer изменил исходное исполнение')
            if not isinstance(data, SyntheticDataset) or data.schedule_hash != plan_hash:
                raise PlannerError('SCIENCE_CHANNEL_OUTPUT_INVALID', 'Observer должен вернуть данные исходного расписания')
            # Only the derived dataset receives a new L4 selection. The source
            # schedule, executed actions and telemetry are not copied or edited.
            data.scenario = data.scenario.clone()
            data.scenario.profile.observation = channel['observation']
            data.scenario.profile.science = channel['science']
            self.planner.registry.resolve('science', data.scenario)
            data.provenance['analysis_channel'] = {**channel, 'source_execution_name': execution.name,
                'source_execution_hash': source_hash, 'source_schedule_hash': plan_hash, 'seed': seed,
                'observation_implementation': observer.spec.implementation_digest,
                'science_implementation': estimator.spec.implementation_digest}
            saved = self.keep(data)
            _check(self.planner)
            science = self.planner.materialize(self.planner.infer(saved))
            eligibility = getattr(estimator, 'evaluation_status', lambda scenario, result: {})(data.scenario, science)
            check = science_check(science, 'science:' + science.name + ':' + science.fingerprint(), evaluation_status=eligibility)
            supported = getattr(observer.generate, '__aps_measured_stage__', None) == 'l4_synthetic_runs'
            rows.append({**channel, 'status': check['status'], 'check': check, 'fidelity': science.fidelity,
                'workflow_status': 'COMPLETE',
                'workflow_placeholder': bool(estimator.spec.capabilities.get('workflow_placeholder')),
                'dataset_name': saved.name, 'dataset_hash': saved.fingerprint(), 'science_name': science.name,
                'science_hash': science.fingerprint(), 'metrics': deepcopy(science.metrics),
                'metric_units': deepcopy(science.metric_units),
                'generation_counter_supported': supported,
                'l4_synthetic_runs': int(calls['l4_synthetic_runs']['attempts']) if supported else None})
        if execution.fingerprint() != source_hash:
            raise PlannerError('SCIENCE_SOURCE_MUTATED', 'Научный анализ изменил исходное исполнение')
        statuses = [row['status'] for row in rows]
        report = {'schema_version': FORMAT, 'source_execution_name': execution.name, 'source_execution_hash': source_hash,
            'source_schedule_hash': plan_hash, 'source_execution_success': execution.success, 'seed': seed, 'channels': rows,
            'workflow_status': 'COMPLETE',
            'status': 'INVALID' if 'INVALID' in statuses else 'VALID' if all(status == 'VALID' for status in statuses) else 'UNKNOWN',
            'scope': 'scientific analyses of one saved execution; no renewed L3 or hardware/dynamics certification',
            'metric_aggregation': 'none; channels retain distinct estimands, units and outcomes', 'hardware_certified': False}
        return self.keep(DataProduct(name='science-channels', format_id=FORMAT, data=report,
            data_schema={'type': 'object', 'required': list(report)}, provenance={'result_hash': digest(report),
                'workflow_placeholder': any(row['workflow_placeholder'] for row in rows)}))


class ScienceChannelsView(ScenarioTask):
    """Прочитать сохранённые результаты каналов без повторного вычисления."""

    TASK = 'science_channels_view'
    READ_ONLY = True
    INPUT_FORMATS: ClassVar = {'dataproduct': (FORMAT,)}

    def run_dataproduct(self, obj, attributes):
        if attributes:
            raise PlannerError('SCIENCE_CHANNEL_INVALID', 'Просмотр не принимает параметры')
        return read_channel_result(self.planner.materialize(obj))


TASKS = (AnalyzeExecutionChannels, ScienceChannelsView)
