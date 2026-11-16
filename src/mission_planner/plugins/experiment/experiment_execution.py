"""Frozen experiment cells on existing worker/trainer tasks and RunManifests."""

import json
import re
from copy import deepcopy
from typing import ClassVar

from mission_planner.domain import DataProduct, MissionProject
from mission_planner.errors import PlannerError
from mission_planner.plugins.experiment.experiment_results import run_key, run_product, run_record
from mission_planner.plugins.experiment.experiments import PROTOCOL_FORMAT, read_protocol
from mission_planner.ports.operation import object_schema
from mission_planner.ports.tasks import ScenarioTask
from mission_planner.storage.local_project_store import digest, file_digest

OUTCOME_FORMAT = 'experiment-case-outcome-1.0'


def select_cell(product, attributes):
    if set(attributes) - {'task', 'compute_budget', 'case_id', 'method_id', 'seed'} or not {'case_id', 'method_id', 'seed'} <= set(attributes):
        raise PlannerError('EXPERIMENT_REQUEST_INVALID', 'Нужны case_id, method_id и seed зафиксированной матрицы')
    protocol = read_protocol(product)
    definition = protocol.to_dict()
    case = next((row for row in definition['inputs']['cases'] if row['case_id'] == attributes['case_id']), None)
    method = next((row for row in definition['methods'] if row['method_id'] == attributes['method_id']), None)
    if case is None or method is None or type(attributes['seed']) is not int or attributes['seed'] not in definition['uncertainty']['seeds']:
        raise PlannerError('EXPERIMENT_RUN_INVALID', 'Ячейка отсутствует в протоколе')
    return protocol, case, method


def family_for(registry, protocol):
    name = protocol.to_dict()['experiment_family']
    found = [plugin.experiment_families[name] for plugin in registry.application_plugins() if name in plugin.experiment_families]
    if len(found) != 1:
        raise PlannerError('EXPERIMENT_FAMILY_UNAVAILABLE', 'Нет единственного установленного исполнителя', family=name)
    return found[0]


class RunExperimentCase(ScenarioTask):
    """Выполнить одну ячейку протокола с прежними MSB движками и очередью worker."""

    TASK = 'run_experiment_case'
    PARAMETERS_SCHEMA = object_schema({'case_id': {'type': 'string', 'minLength': 1},
        'method_id': {'type': 'string', 'minLength': 1}, 'seed': {'type': 'integer'}},
        required=('case_id', 'method_id', 'seed'), error_code='EXPERIMENT_REQUEST_INVALID')
    RESULT_TYPES = (DataProduct,)
    RESULT_FORMATS = (OUTCOME_FORMAT,)

    @classmethod
    def validate_parameters(cls, obj, attributes, context):
        """Check the fixed matrix before running its selected family."""
        protocol, _, _ = select_cell(context.materialize(obj), attributes)
        family = family_for(context.registry, protocol)
        family.validate(protocol)
        if family.execution_kind != cls.EXECUTION_KIND:
            raise PlannerError('EXPERIMENT_QUEUE_INVALID', 'Семейство требует другую очередь')
    INPUT_FORMATS: ClassVar = {'dataproduct': (PROTOCOL_FORMAT,)}

    @classmethod
    def submission_budget(cls, obj, attributes):
        protocol, _, _ = select_cell(obj, attributes)
        budget = protocol.to_dict()['compute_budget']
        return {key: budget[key] for key in ('wall_time_s', 'cpu_time_s', 'cpu_count', 'rss_bytes', 'simulator_calls')}

    @classmethod
    def execution_requirements(cls, obj, attributes):
        protocol, _, _ = select_cell(obj, attributes)
        budget = protocol.to_dict()['compute_budget']
        return {key: budget[key] for key in ('blas_threads', 'gpu_count', 'gpu_vram_bytes', 'disk_bytes')}

    def run_dataproduct(self, obj, attributes):
        product = self.planner.materialize(obj)
        protocol, case, method = select_cell(product, attributes)
        directory = self.planner.run_directory
        if directory is None or not (directory / 'request.json').is_file():
            raise PlannerError('RUN_CONTEXT_REQUIRED', 'Ячейка запускается через JobManager с зафиксированным бюджетом')
        submitted = json.loads((directory / 'request.json').read_text())
        if submitted['operation'] != 'run_task' or submitted['object_name'] != obj.name or submitted['execution_kind'] != self.EXECUTION_KIND:
            raise PlannerError('EXPERIMENT_CONTEXT_MISMATCH', 'Запрос worker не соответствует протоколу')
        expected = self.submission_budget(product, attributes)
        if any(submitted['attributes']['compute_budget'].get(key) != value for key, value in expected.items()):
            raise PlannerError('TASK_BUDGET_CONFLICT', 'Исполнитель получил другой бюджет')
        if submitted.get('execution_requirements') != self.execution_requirements(product, attributes):
            raise PlannerError('TASK_BUDGET_CONFLICT', 'Процессные требования отличаются от протокола')
        family = family_for(self.planner.registry, protocol)
        if family.execution_kind != self.EXECUTION_KIND:
            raise PlannerError('EXPERIMENT_QUEUE_MISMATCH', 'Семейству нужна другая очередь')
        family.validate(protocol)
        source_hash = digest(case['snapshot'])
        outcome = family.run_case(self.planner, protocol, deepcopy(case), deepcopy(method), attributes['seed'])
        if source_hash != case['input_hash']:
            raise PlannerError('EXPERIMENT_INPUT_CHANGED', 'Исходный snapshot изменился')
        # Normalize immediately with explicitly unknown final process resources;
        # the collector later binds the supervisor's completed receipt.
        if not isinstance(outcome, dict) or set(outcome) != {'status', 'metrics', 'verified_scopes', 'checks', 'provenance'}:
            raise PlannerError('EXPERIMENT_OUTCOME_INVALID', 'Исполнитель вернул неверный контракт исхода')
        unknown_usage = dict.fromkeys(('wall_time_s', 'cpu_time_s', 'peak_rss_bytes', 'peak_gpu_vram_bytes', 'simulator_calls', 'disk_bytes'))
        run_record(protocol, case_id=case['case_id'], method_id=method['method_id'], seed=attributes['seed'],
                   observed_input_hash=source_hash, resource_usage=unknown_usage, **outcome)
        value = {'schema_version': OUTCOME_FORMAT, 'protocol_hash': protocol.content_hash,
            'case_id': case['case_id'], 'method_id': method['method_id'], 'seed': attributes['seed'],
            'input_hash': source_hash, 'job_id': directory.name, 'outcome': deepcopy(outcome),
            'resource_status': 'awaiting_supervisor_receipt'}
        value['outcome_hash'] = digest(value)
        return self.keep(DataProduct(name='experiment-case', format_id=OUTCOME_FORMAT, data=value,
            data_schema={'type': 'object', 'required': ['outcome_hash', 'protocol_hash', 'job_id', 'outcome']},
            provenance={'outcome_hash': value['outcome_hash'], 'protocol_hash': protocol.content_hash,
                        'run_key': run_key(protocol.content_hash, case['case_id'], method['method_id'], attributes['seed'])}))


class RunTrainingExperimentCase(RunExperimentCase):
    """Выполнить ячейку зарегистрированного учебного семейства в прежней trainer очереди."""

    TASK = 'run_training_experiment_case'
    EXECUTION_KIND = 'trainer'


class ExperimentMatrix(ScenarioTask):
    """Показать обычные enqueue-запросы матрицы, без автоматического запуска при чтении."""

    TASK = 'experiment_matrix'
    PARAMETERS_SCHEMA = object_schema(error_code='EXPERIMENT_REQUEST_INVALID')
    RESULT_TYPES = (dict,)
    READ_ONLY = True
    INPUT_FORMATS: ClassVar = {'dataproduct': (PROTOCOL_FORMAT,)}

    def run_dataproduct(self, obj, attributes):
        if attributes:
            raise PlannerError('EXPERIMENT_REQUEST_INVALID', 'Матрица закреплена протоколом')
        protocol = read_protocol(self.planner.materialize(obj))
        family = family_for(self.planner.registry, protocol)
        family.validate(protocol)
        definition = protocol.to_dict()
        task = RunTrainingExperimentCase.TASK if family.execution_kind == 'trainer' else RunExperimentCase.TASK
        return {'protocol_hash': protocol.content_hash, 'execution_kind': family.execution_kind,
            'requests': [{'operation': 'run_task', 'object_name': obj.name,
                          'attributes': {'task': task, 'case_id': case['case_id'], 'method_id': method['method_id'], 'seed': seed},
                          'run_key': run_key(protocol.content_hash, case['case_id'], method['method_id'], seed)}
                         for case in definition['inputs']['cases'] for method in definition['methods']
                         for seed in definition['uncertainty']['seeds']]}


class CollectExperimentRun(ScenarioTask):
    """Связать завершённый worker, его RunManifest и ресурсный receipt с записью сравнения."""

    TASK = 'collect_experiment_run'
    PARAMETERS_SCHEMA = object_schema({'job_id': {'type': 'string', 'pattern': '^[0-9a-f]{32}$'}},
        required=('job_id',), error_code='EXPERIMENT_REQUEST_INVALID')
    RESULT_TYPES = (DataProduct,)
    INPUT_FORMATS: ClassVar = {'dataproduct': (PROTOCOL_FORMAT,)}

    def run_dataproduct(self, obj, attributes):
        job_id = attributes.get('job_id')
        if set(attributes) != {'job_id'} or not isinstance(job_id, str) or not re.fullmatch('[0-9a-f]{32}', job_id):
            raise PlannerError('EXPERIMENT_REQUEST_INVALID', 'Нужен ID завершённого job')
        store = self.planner.artifact_store
        if store is None:
            raise PlannerError('RUN_CONTEXT_REQUIRED', 'Для сбора результата нужен ProjectStore')
        from mission_planner.app.job_manager import JobManager
        job = JobManager(store).get(job_id)
        if job['project_id'] != self.planner.project.name:
            raise PlannerError('EXPERIMENT_CONTEXT_MISMATCH', 'Запуск относится к другому проекту')
        if job['status'] not in {'COMPLETE', 'FAILED', 'CANCELLED'}:
            raise PlannerError('EXPERIMENT_RUN_PENDING', 'Запуск ещё не завершён; PAUSED не считается отказом')
        directory = store.project_path(job['project_id']) / 'runs' / job_id
        receipt_path = directory / 'execution-receipt.json'
        if not receipt_path.is_file():
            raise PlannerError('EXPERIMENT_RUN_PENDING', 'Supervisor ещё не закрепил конечный ресурсный receipt')
        receipt = json.loads(receipt_path.read_text())
        receipt_hash = receipt.pop('receipt_hash', None)
        if receipt_hash != digest(receipt) or not receipt.get('process_finished') or receipt.get('job_status') != job['status']:
            raise PlannerError('EXPERIMENT_RECEIPT_CHANGED', 'Ресурсный receipt не соответствует завершённому job')
        for key, name in (('request_sha256', 'request.json'), ('input_project_sha256', 'input-project.json'), ('manifest_sha256', 'manifest.json')):
            if receipt.get(key) != (file_digest(directory / name) if (directory / name).is_file() else None):
                raise PlannerError('EXPERIMENT_RECEIPT_CHANGED', 'Исходные файлы receipt изменились', file=name)
        request = json.loads((directory / 'request.json').read_text())
        if request['operation'] != 'run_task' or request['attributes'].get('task') not in (RunExperimentCase.TASK, RunTrainingExperimentCase.TASK):
            raise PlannerError('EXPERIMENT_CONTEXT_MISMATCH', 'Запуск не является ячейкой протокола')
        source = MissionProject.from_dict(json.loads((directory / 'input-project.json').read_text()))
        original = self.planner.materialize(source.get_item(request['object_name']))
        protocol, case, method = select_cell(original, request['attributes'])
        if protocol.content_hash != read_protocol(self.planner.materialize(obj)).content_hash:
            raise PlannerError('EXPERIMENT_CONTEXT_MISMATCH', 'Запуск выполнен по другой версии протокола')
        manifest = json.loads((directory / 'manifest.json').read_text()) if (directory / 'manifest.json').is_file() else None
        outcome = {'status': 'UNKNOWN', 'metrics': {}, 'verified_scopes': [], 'checks': {},
                   'provenance': {'execution_failure': job['error'], 'job_status': job['status']}}
        if job['status'] == 'COMPLETE':
            product = self.planner.materialize(self.planner.project.get_item(job['result_name']))
            if (not manifest or manifest['state'] != 'COMPLETE' or product.format_id != OUTCOME_FORMAT
                    or not any(row['name'] == product.name and row['fingerprint'] == self.planner.project.get_item(product.name).fingerprint()
                               for row in manifest.get('provenance', {}).get('outputs', []))):
                raise PlannerError('EXPERIMENT_RESULT_CHANGED', 'Результат не подтверждён RunManifest')
            raw = deepcopy(product.data)
            expected = raw.pop('outcome_hash', None)
            if expected != digest(raw) or expected != product.provenance.get('outcome_hash') or raw['job_id'] != job_id:
                raise PlannerError('EXPERIMENT_RESULT_CHANGED', 'Содержимое результата изменилось')
            if any(raw[key] != expected for key, expected in {'protocol_hash': protocol.content_hash,
                   'case_id': case['case_id'], 'method_id': method['method_id'], 'seed': request['attributes']['seed'],
                   'input_hash': case['input_hash']}.items()):
                raise PlannerError('EXPERIMENT_CONTEXT_MISMATCH', 'Результат относится к другой ячейке')
            outcome = raw['outcome']
        environment = receipt.get('environment')
        outcome['provenance'].update(job_id=job_id, execution_receipt_hash=receipt_hash,
            manifest_sha256=receipt['manifest_sha256'], accounting=receipt['accounting'],
            versions=manifest.get('versions') if manifest else None)
        if environment is not None:
            outcome['provenance']['hardware_identity'] = environment['hardware_identity']
        for metric in protocol.metrics:
            if metric.metric_id.startswith('compute:'):
                key = metric.metric_id.removeprefix('compute:')
                unit = {'wall_time_s': 's', 'cpu_time_s': 's', 'peak_rss_bytes': 'byte', 'peak_gpu_vram_bytes': 'byte',
                        'simulator_calls': '1', 'disk_bytes': 'byte'}.get(key)
                if unit:
                    outcome['metrics'][metric.metric_id] = {'value': receipt['resource_usage'][key], 'unit': unit,
                        'source_ref': 'execution-receipt:' + receipt_hash}
        record = run_record(protocol, case_id=case['case_id'], method_id=method['method_id'], seed=request['attributes']['seed'],
                            observed_input_hash=case['input_hash'], resource_usage=receipt['resource_usage'], **outcome)
        result = run_product(protocol, record)
        result.artifacts = {'execution_receipt': store.put_artifact_file(job['project_id'], receipt_path,
            role='execution-receipt', media_type='application/json')}
        if manifest is not None:
            result.artifacts['run_manifest'] = store.put_artifact_file(job['project_id'], directory / 'manifest.json',
                role='run-manifest', media_type='application/json')
        return self.keep(result)


TASKS = (RunExperimentCase, RunTrainingExperimentCase, ExperimentMatrix, CollectExperimentRun)
