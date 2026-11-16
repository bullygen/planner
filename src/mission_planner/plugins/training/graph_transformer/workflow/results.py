"""Training §52: сохраняемый итог L1/L2; отчёт не меняет допуск модели.

Читает контракты, малые сводки и ссылки. Веса, episodes, benchmark records
и телеметрия не десериализуются; физические модели и обучение не запускаются.
"""

import json
import os
import platform
from copy import deepcopy
from datetime import UTC, datetime
from functools import lru_cache
from importlib.resources import files

from jsonschema import Draft202012Validator

from mission_planner.domain import BenchmarkRun, DataProduct
from mission_planner.errors import PlannerError
from mission_planner.plugins.training.core.storage import by_role, publish_json, read_json
from mission_planner.plugins.training.graph_transformer.data.manifests import validate_dataset_manifest
from mission_planner.plugins.training.graph_transformer.evaluation.approval import benchmark_role
from mission_planner.plugins.training.graph_transformer.evaluation.benchmark_evidence import read_summary
from mission_planner.plugins.training.graph_transformer.model.contracts import validate_model_contract
from mission_planner.ports.operation import object_schema
from mission_planner.ports.tasks import ScenarioTask
from mission_planner.storage.local_project_store import digest


def training_hardware(torch, device):
    """Фактический вычислитель этой попытки; CPU metadata не инициирует CUDA."""
    value = {'device': device, 'machine': platform.machine(), 'system': platform.system(),
             'logical_cpu_count': os.cpu_count(), 'torch_cpu_threads': torch.get_num_threads(),
             'torch_version': str(torch.__version__)}
    if hasattr(os, 'sched_getaffinity'):
        value['cpu_affinity'] = sorted(os.sched_getaffinity(0))
    if device == 'cuda':
        index = torch.cuda.current_device()
        properties = torch.cuda.get_device_properties(index)
        value['cuda'] = {'index': index, 'name': properties.name, 'total_memory_bytes': properties.total_memory,
                         'compute_capability': [properties.major, properties.minor]}
    return value


def begin_training_context(planner, dataset, configuration, versions, hardware, *, previous=None, resumed=False,
                           attempt_started_at=None):
    """Сохранить фактическое начало/устройство попытки, без имени каталога как ID."""
    now = attempt_started_at or datetime.now(UTC).isoformat()
    previous = deepcopy(previous or {})
    old = previous.get('run_metadata', {})
    pipeline = {'training': {'operation': 'train', 'obj': dataset.name, 'configuration': deepcopy(configuration)}}
    return {'project_id': planner.project.name, 'pipeline_id': 'pipeline-' + digest(pipeline),
            'pipeline': pipeline, 'pipeline_scope': 'msb_training_request',
            'run_metadata': {'code_commit': versions.get('application_source', {}).get('git_commit'),
                'seeds': [configuration['seed']], 'started_at': old.get('started_at') if resumed else now,
                'finished_at': None,
                'hardware': {'attempts': [*old.get('hardware', {}).get('attempts', []),
                                         {'started_at': now, **deepcopy(hardware)}]}}}


@lru_cache(maxsize=1)
def result_schema():
    schema = json.loads(files(__package__).joinpath('schemas/training-run-result-1.0.json').read_text())
    Draft202012Validator.check_schema(schema)
    return schema


def _recommendation(results):
    """Только сохранённые gates; неполное/устаревшее evidence не даёт допуска."""
    reasons, rejected = [], False
    for role in ('l1', 'l2'):
        row = results.get(role)
        if row is None:
            reasons.append('BENCHMARK_MISSING:' + role)
        elif row['status'] != 'recorded':
            reasons.append('BENCHMARK_SUMMARY_UNAVAILABLE:' + role)
        elif row['versions_current'] is not True:
            reasons.append('BENCHMARK_VERSION_MISMATCH:' + role)
        else:
            gates, passed = row['metrics'].get('gates'), row['metrics'].get('passed')
            if (not isinstance(gates, dict) or not gates or any(type(flag) is not bool for flag in gates.values())
                    or type(passed) is not bool or passed != all(gates.values())):
                raise PlannerError('TRAINING_RESULT_INVALID', 'Нужны согласованные gates и passed')
            if passed is False:
                rejected = True
                reasons.append('MODEL_BENCHMARK_FAILED:' + role)
    return ('REJECTED' if rejected else ('MANUAL_REVIEW' if reasons else 'VALIDATED')), reasons


def validate_training_result(value):
    """Структура, конечность JSON и связь итогового отчёта с ModelContract."""
    try:
        json.dumps(value, allow_nan=False)
    except (TypeError, ValueError) as error:
        raise PlannerError('TRAINING_RESULT_INVALID', 'Итог обучения должен быть конечным JSON') from error
    errors = list(Draft202012Validator(result_schema()).iter_errors(value))
    if errors:
        raise PlannerError('TRAINING_RESULT_INVALID', 'Неполный или неверный TrainingRun result',
                           paths=[list(error.absolute_path) for error in errors])
    contract = validate_model_contract(value['model_contract'])
    if (value['training_run_id'] != contract['training_run_id'] or value['dataset_id'] != contract['training_dataset_id']
            or digest({'configuration': value['training_config'], 'dataset': value['dataset_id'], 'versions': contract['versions']}) != value['training_run_id']):
        raise PlannerError('TRAINING_RESULT_INVALID', 'ID отчёта не соответствует конфигурации/контракту')
    if (value['run_metadata']['code_commit'] != contract['versions'].get('application_source', {}).get('git_commit')
            or value['run_metadata']['seeds'] != [value['training_config']['seed']]
            or value['artifacts']['model-weights']['sha256'] != contract['weights_sha256']):
        raise PlannerError('TRAINING_RESULT_INVALID', 'Версии, seed или веса не соответствуют контракту обучения')
    if any(row.get('status') == 'recorded' and (row.get('model_hash') != contract['weights_sha256']
            or row.get('dataset_hash') != value['dataset_id']) for row in value['benchmark']['results'].values()):
        raise PlannerError('TRAINING_RESULT_INVALID', 'Benchmark относится к другой модели или датасету')
    try:
        recommendation, reasons = _recommendation(value['benchmark']['results'])
    except (KeyError, TypeError) as error:
        raise PlannerError('TRAINING_RESULT_INVALID', 'Неполное benchmark evidence') from error
    if recommendation != value['promotion_recommendation'] or reasons != value['recommendation_reasons']:
        raise PlannerError('TRAINING_RESULT_INVALID', 'Рекомендация противоречит сохранённым критериям')
    dates = []
    for field in ('started_at', 'finished_at'):
        raw = value['run_metadata'][field]
        if raw is None:
            dates.append(None)
            continue
        try:
            stamp = datetime.fromisoformat(raw)
            if stamp.tzinfo is None:
                raise ValueError('timezone required')
        except ValueError as error:
            raise PlannerError('TRAINING_RESULT_INVALID', 'Нужны календарные даты с часовым поясом') from error
        dates.append(stamp)
    if all(dates) and dates[0] > dates[1]:
        raise PlannerError('TRAINING_RESULT_INVALID', 'Завершение обучения предшествует началу')
    return value


def _epoch_metrics(run, contract, split):
    """Короткие значения выбранного checkpoint; вся история остаётся по ссылке."""
    selected = contract['checkpoint_selection']
    match, count = None, 0
    for row in run.metrics.get('history', []):
        if split in row:
            count += 1
            if row.get('stage') == selected['stage'] and row.get('epoch') == selected['epoch']:
                match = {'stage': row['stage'], 'epoch': row['epoch'], 'values': deepcopy(row[split])}
    history_ref = next((ref.to_dict() for ref in run.artifacts if ref.role == 'training-metrics'), None)
    return {'status': 'recorded' if match else 'not_recorded', 'selected_checkpoint': match,
            'epochs_recorded': count, 'history_ref': history_ref}


def training_result(planner, run, *, benchmarks=()):
    """Собрать итог из сохранённых полей; null обозначает неизвестное происхождение."""
    if run.state != 'COMPLETE':
        raise PlannerError('TRAINING_RESULT_INCOMPLETE', 'Итоговый отчёт требует завершённый TrainingRun')
    contract = validate_model_contract(read_json(planner, by_role(run, 'model-contract')))
    manifest = validate_dataset_manifest(read_json(planner, by_role(run, 'dataset-manifest')))
    if manifest != run.dataset_manifest or by_role(run, 'model-weights').sha256 != contract['weights_sha256']:
        raise PlannerError('TRAINING_RESULT_SOURCE_MISMATCH', 'TrainingRun, dataset или веса не соответствуют контракту')
    results = {}
    current = None
    for benchmark in benchmarks:
        if not isinstance(benchmark, BenchmarkRun):
            raise PlannerError('BENCHMARK_REQUIRED', 'Выберите сохранённый BenchmarkRun')
        role = benchmark_role(benchmark.configuration)
        if role in results:
            raise PlannerError('BENCHMARK_ROLE_DUPLICATE', 'Для каждой роли нужен один benchmark')
        if benchmark.model_hash != contract['weights_sha256'] or benchmark.dataset_hash != manifest['dataset_id']:
            raise PlannerError('BENCHMARK_MODEL_MISMATCH', 'Benchmark относится к другой модели или датасету')
        summary = read_summary(planner, benchmark, contract)
        if summary is None:
            results[role] = {'status': 'evidence_unavailable', 'name': benchmark.name}
            continue
        if current is None:
            from mission_planner.app.provenance import software_manifest
            current = software_manifest(planner=planner)
        fresh = summary['versions'] == current
        results[role] = {'status': 'recorded', 'name': benchmark.name, 'versions_current': fresh, **summary}
    required_roles = ('l1', 'l2')  # Контракт текущей совместной L1/L2 сети.
    recommendation, reasons = _recommendation(results)
    metrics = {split: _epoch_metrics(run, contract, split) for split in ('train', 'validation')}
    for split in ('test', 'ood_test'):
        fields = ('test_instances', 'test_families', 'algorithms', 'intervals') if split == 'test' else ('ood_instances', 'ood_algorithms')
        values = {role: {key: row['metrics'][key] for key in fields if key in row['metrics']}
                  for role, row in results.items() if row['status'] == 'recorded'}
        metrics[split] = {'status': 'recorded' if any(values.values()) else 'not_recorded', 'benchmarks': values}
    context = run.provenance.get('training_result_context', {})
    metadata = deepcopy(context.get('run_metadata', {}))
    for key, default in {'code_commit': contract['versions'].get('application_source', {}).get('git_commit'),
                         'seeds': [run.config['seed']], 'hardware': {}, 'started_at': None, 'finished_at': None}.items():
        metadata.setdefault(key, default)
    metadata.update(source_project_id=context.get('project_id'), pipeline_scope=context.get('pipeline_scope'),
                    availability={key: 'recorded' if metadata[key] not in (None, {}) else 'not_recorded'
                                  for key in ('code_commit', 'hardware', 'started_at', 'finished_at')})
    artifacts = {}
    for reference in run.artifacts:
        if reference.role == 'training-result':
            continue  # Отчёт не ссылается рекурсивно на предыдущую версию самого себя.
        if reference.role in artifacts:
            raise PlannerError('TRAINING_RESULT_SOURCE_MISMATCH', 'Повтор роли артефакта обучения')
        artifacts[reference.role] = reference.to_dict()
    value = {'schema_version': 'planner-training-run-result-1.0', 'training_run_id': contract['training_run_id'],
        'project_id': planner.project.name, 'pipeline_id': context.get('pipeline_id'), 'dataset_id': manifest['dataset_id'],
        'model_contract': contract, 'training_config': deepcopy(run.config),
        'checkpoints': [ref for role, ref in artifacts.items() if role in ('model-weights', 'training-resume')],
        'metrics': metrics, 'benchmark': {'baseline_engine': 'gds', 'required_roles': list(required_roles), 'results': results},
        'simulator_provenance': {'selection_scope': 'saved_dataset_profiles', 'simulators': manifest['simulators'],
            'l4_generators': manifest['l4_generators'], 'domain_versions': manifest['domain_versions'],
            'dataset_hashes': manifest['hashes'], 'dataset_manifest_ref': by_role(run, 'dataset-manifest').to_dict(),
            'training_versions': contract['versions']},
        'artifacts': artifacts, 'run_metadata': metadata, 'promotion_recommendation': recommendation,
        'recommendation_reasons': reasons, 'training_summary': {key: run.metrics[key] for key in ('best', 'parameters', 'wall_s') if key in run.metrics}}
    return validate_training_result(value)


def attach_training_result(planner, run):
    """Завершённое обучение сразу публикует итог с ожидающим benchmark статусом."""
    reference = publish_json(planner, 'training-result', training_result(planner, run))
    run.artifacts = [ref for ref in run.artifacts if ref.role != 'training-result'] + [reference]
    return run


class TrainingResult(ScenarioTask):
    """Сформировать итоговый отчёт обучения."""

    TASK = 'training_result'
    PARAMETERS_SCHEMA = object_schema({'benchmarks': {'type': 'array', 'maxItems': 2,
        'items': {'type': 'string', 'minLength': 1}}}, error_code='REPORT_ARGUMENT_INVALID')
    RESULT_TYPES = (DataProduct,)

    def run_trainingrun(self, obj, attributes):
        """Явные имена benchmark; общий run_task сохраняет DataProduct и MSB journal."""
        names = attributes.get('benchmarks', [])
        if (set(attributes) - {'benchmarks'} or not isinstance(names, list) or len(names) > 2
                or any(not isinstance(name, str) or not name for name in names)):
            raise PlannerError('REPORT_ARGUMENT_INVALID', 'benchmarks должен содержать имена сохранённых BenchmarkRun')
        value = training_result(self.planner, obj, benchmarks=[self.planner.project.get_item(name) for name in names])
        reference = publish_json(self.planner, 'training-result', value)
        return self.keep(DataProduct(name='training-result', format_id=value['schema_version'], data=value,
            data_schema=deepcopy(result_schema()), artifacts={'report': reference},
            provenance={'training_run': obj.name, 'training_fingerprint': obj.fingerprint()}))
