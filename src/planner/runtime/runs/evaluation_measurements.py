"""Общий MSB workflow: измерения evaluate вне воспроизводимого графа науки MSB.

В памяти остаётся один последний receipt. Worker дописывает JSONL и публикует
его content-addressed ссылкой в RunManifest после расчёта. Импорт/экспорт
проектов переносит этот артефакт обычным bundle. Чтение JSONL потоковое.
"""

from contextlib import ExitStack
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
from time import perf_counter
from threading import Lock
from uuid import uuid4

from msb_arch import Response

from planner.domain import ArtifactRef, ExperimentIntent, PlanEvaluation, RunManifest, ScheduleCandidate
from planner.domain.plans import schedule_hash
from planner.errors import PlannerError
from planner.ports.execution.measurements import measure_engine_calls
from planner.storage.local_project_store import safe_path

FILENAME = 'evaluation-measurements.jsonl'
ROLE = 'evaluation-measurements'
SCHEMA = 'evaluation-measurement-1.0'
METHODS = {'l3_simulator_calls': ('twin', 'simulate_nominal'), 'l4_synthetic_runs': ('observation', 'generate')}
MAX_RECORD_BYTES = 1024 * 1024  # Формат компактной записи, не лимит научных данных/памяти задания.


def _utc():
    """UTC timestamp относится к запуску; научные времена остаются в snapshot."""
    return datetime.now(timezone.utc).isoformat()


def _reject_nonfinite(value):
    """NaN/Infinity не входят в wire JSON, даже внутри необязательной диагностики."""
    raise PlannerError('REPORT_MEASUREMENT_INVALID', 'Неконечная JSON константа: ' + value)


class EvaluationMeasurements:
    """Public MSB interceptor: handler/result не меняются из-за показаний часов."""

    def __init__(self, planner):
        self.planner = planner
        self.latest = None
        self._write_lock = Lock()

    def __call__(self, request, call_next):
        obj = request.get('obj')
        if request.get('operation') != 'evaluate' or not isinstance(obj, (ExperimentIntent, ScheduleCandidate)):
            return call_next(request)
        supported, engines = {}, {}
        for stage, (kind, method) in METHODS.items():
            engine = self.planner.registry.engines.get((kind, getattr(obj.snapshot.profile, kind)))
            supported[stage] = getattr(getattr(engine, method, None), '__aps_measured_stage__', None) == stage
        for kind in ('outer', 'scheduler', 'twin', 'observation', 'science'):
            engine = self.planner.registry.engines.get((kind, getattr(obj.snapshot.profile, kind)))
            if engine is not None:
                spec = engine.spec
                engines[kind] = {key: getattr(spec, key) for key in
                    ('name', 'plugin_version', 'implementation_digest', 'contract_version')}
        started_at, started = _utc(), perf_counter()
        response, result, error_type = None, None, None
        with measure_engine_calls() as calls, ExitStack() as stack:
            extra = {plugin.name: {name: stack.enter_context(factory())
                     for name, factory in plugin.measurement_scopes.items()}
                     for plugin in self.planner.registry.application_plugins() if plugin.measurement_scopes}
            try:
                response = call_next(request)
                public_response = response if isinstance(response, Response) else Response(response)
                result = public_response.value
                error_type = public_response.error_type
                return response
            except BaseException as error:
                error_type = type(error).__name__
                raise
            finally:
                elapsed = perf_counter() - started
                finished_at = _utc()
                evaluation = result if isinstance(result, PlanEvaluation) else None
                receipt = {
                    'schema': SCHEMA, 'id': uuid4().hex, 'operation': 'evaluate',
                    'intent_ref': obj.name, 'evaluation_ref': evaluation.name if evaluation else None,
                    'schedule_hash': schedule_hash(evaluation.schedule) if evaluation else None,
                    'started_at': started_at, 'finished_at': finished_at, 'request_completed': evaluation is not None,
                    'error_type': error_type, 'random_seed': obj.seed if isinstance(obj, ExperimentIntent) else obj.snapshot.seed, 'engines': engines,
                    'scope': 'one_evaluate_request_including_repair_and_nested_assessment',
                    'planning_wall_time_s': elapsed,
                    **{stage: int(calls[stage]['attempts']) if supported[stage] else None for stage in METHODS},
                    'counter_support': supported,
                    'stage_details': {stage: {key: int(calls[stage][key]) for key in
                        ('attempts', 'returned', 'exceptions', 'unsuccessful_forecasts')} for stage in METHODS},
                    'plugin_measurements': {plugin: {name: value.result() for name, value in entries.items()}
                                            for plugin, entries in extra.items()},
                    'metric_units': {'planning_wall_time_s': 's', **{stage: '1' for stage in METHODS}},
                    'cache_scope': 'actual_method_entries; no attribution of earlier cached computations',
                }
                self.save(receipt)

    def save(self, receipt):
        """Последний receipt и append согласованы; lock не охватывает вычисления."""
        with self._write_lock:
            self.latest = receipt
            if self.planner.run_directory is not None:
                directory = Path(self.planner.run_directory)
                directory.mkdir(parents=True, exist_ok=True)
                line = (json.dumps(receipt, ensure_ascii=False, allow_nan=False, separators=(',', ':')) + '\n').encode()
                if len(line) > MAX_RECORD_BYTES:
                    raise PlannerError('MEASUREMENT_RECORD_TOO_LARGE', 'Запись измерения превышает размер формата 1 MiB')
                with (directory / FILENAME).open('ab') as stream:
                    stream.write(line)
                    stream.flush()
                    os.fsync(stream.fileno())


def publish_measurements(store, project_id, directory, manifest, result):
    """Worker публикует весь JSONL без чтения в RAM; manifest добавляется вне MSB journal."""
    path = Path(directory) / FILENAME
    if not path.is_file():
        return
    ref = store.put_artifact_file(project_id, path, role=ROLE, media_type='application/x-ndjson')
    manifest.provenance['evaluation_measurements'] = ref.to_dict()
    manifest.provenance['result_ref'] = getattr(result, 'name', None)


def read_measurement(store, project_id, reference, evaluation, *, measurement_id=None):
    """Последний завершённый вызов этой оценки; весь blob проверяется по hash/size.

Память O(размер одной компактной записи), независимо от числа кандидатов L1.
measurement_id позволяет явно выбрать более раннее измерение из того же run.
"""
    ref = reference if isinstance(reference, ArtifactRef) else ArtifactRef.from_dict(reference)
    if ref.role != ROLE or ref.media_type != 'application/x-ndjson':
        raise PlannerError('REPORT_MEASUREMENT_INVALID', 'Нужен артефакт измерений evaluate')
    path = safe_path(store.project_path(project_id), ref.relative_path)
    hasher, size, selected, matches = hashlib.sha256(), 0, None, 0
    identity = schedule_hash(evaluation.schedule)
    with path.open('rb') as stream:
        while line := stream.readline(MAX_RECORD_BYTES + 1):
            if len(line) > MAX_RECORD_BYTES or not line.endswith(b'\n'):
                raise PlannerError('REPORT_MEASUREMENT_INVALID', 'Повреждённая или слишком большая запись измерения')
            hasher.update(line); size += len(line)
            try:
                item = json.loads(line, parse_constant=_reject_nonfinite)
            except (ValueError, UnicodeError) as error:
                raise PlannerError('REPORT_MEASUREMENT_INVALID', 'Повреждённый JSON измерения') from error
            if not isinstance(item, dict) or item.get('schema') != SCHEMA:
                raise PlannerError('REPORT_MEASUREMENT_INVALID', 'Неизвестный формат измерения')
            if (item.get('evaluation_ref') == evaluation.name and item.get('schedule_hash') == identity
                    and item.get('request_completed') is True):
                matches += 1
                if measurement_id is None or item.get('id') == measurement_id:
                    selected = item
    if size != ref.size_bytes or hasher.hexdigest() != ref.sha256:
        raise PlannerError('ARTIFACT_CORRUPTED', 'Артефакт измерений изменён')
    if selected is None:
        raise PlannerError('REPORT_MEASUREMENT_MISSING', 'В выбранном запуске нет измерения этой версии результата')
    return selected, {'selection': 'explicit_id' if measurement_id else 'latest_matching_evaluation_in_run',
                      'matching_evaluations_in_run': matches, 'artifact': ref.to_dict()}


def select_measurement(planner, evaluation, *, run_name=None, measurement_id=None):
    """Автоматически — последний in-process вызов либо единственный прямой job.

Для кандидата из optimization run или нескольких jobs пользователь выбирает
RunManifest явно. Нет смешивания одного измерения с другим schedule_hash.
"""
    if run_name is None:
        latest = planner.measurements.latest
        if (latest and latest.get('evaluation_ref') == evaluation.name
                and latest.get('schedule_hash') == schedule_hash(evaluation.schedule)
                and (measurement_id is None or measurement_id == latest.get('id'))):
            return latest, {'selection': 'latest_in_process_evaluation'}
        manifests = [item for item in planner.project.get_items() if isinstance(item, RunManifest)
                     and item.provenance.get('result_ref') == evaluation.name
                     and item.provenance.get('evaluation_measurements')]
        if len(manifests) != 1:
            if measurement_id is not None:
                raise PlannerError('REPORT_MEASUREMENT_MISSING', 'Укажите run_name для выбора измерения')
            return None, {'selection': 'not_selected', 'matching_direct_runs': len(manifests)}
        run = manifests[0]
    else:
        run = planner.project.get_item(run_name)
    if not isinstance(run, RunManifest) or not run.provenance.get('evaluation_measurements'):
        raise PlannerError('REPORT_MEASUREMENT_INVALID', 'Выберите RunManifest с измерениями evaluate')
    if planner.artifact_store is None:
        raise PlannerError('ARTIFACT_STORE_REQUIRED', 'Для сохранённого измерения нужен ProjectStore')
    value, source = read_measurement(planner.artifact_store, planner.project.name,
                                    run.provenance['evaluation_measurements'], evaluation,
                                    measurement_id=measurement_id)
    source.update(run_name=run.name, run_state=run.state, source_sha256=run.versions.get('source_sha256'))
    return value, source
