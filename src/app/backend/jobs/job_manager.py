"""Durable job index в SQLite; источником расчёта остаётся immutable file snapshot."""

import json
import os
import sqlite3
import uuid
from contextlib import ExitStack, contextmanager, nullcontext
from typing import ClassVar

from aps_app.jobs.invocation import job_subject, utc_now
from planner.errors import PlannerError
from planner.storage.local_project_store import atomic_json, json_bytes


def _standard_queues():
    """Compatibility names and legacy database migration derive from the shared contracts."""
    from planner.operations.contracts import planning_contracts
    from planner.plugins.training.core.contracts import operation_contracts
    return {item.operation: item.execution_kind for item in (*planning_contracts(), *operation_contracts())}


class JobManager:
    """Atomic claim и управление pause/cancel; server не выполняет heavy operations."""

    TRAINING_OPERATIONS: ClassVar = {name for name, kind in _standard_queues().items() if kind == 'trainer'}
    HEAVY_OPERATIONS: ClassVar = {name for name, kind in _standard_queues().items() if kind in {'worker', 'trainer'}}

    def __init__(self, store, *, plugins=None, queue_store=None, database_url=None, lease_seconds=30.):
        self.store = store
        from planner.runtime.registry import EngineRegistry
        self.registry = EngineRegistry(plugins=plugins)
        from planner import MissionPlanner
        from planner.runtime.operation_catalogue import assemble_operations
        _, self.catalogue = assemble_operations(self.registry.application_plugins(), MissionPlanner.operation_implementations())
        descriptors = self.catalogue.describe().values()
        self.HEAVY_OPERATIONS = {item['operation'] for item in descriptors if item['execution_kind'] in {'worker', 'trainer'}}
        self.TRAINING_OPERATIONS = {item['operation'] for item in descriptors
                                    if item['task'] is None and item['execution_kind'] == 'trainer'}
        self.path = store.root / "aps.sqlite"
        from aps_app.db.database import Database
        from aps_app.jobs.queue_store import SQLQueueStore
        if queue_store is None:
            url = database_url or os.environ.get('APS_DATABASE_URL')
            database = Database.for_root(store.root, url=url)
            queue_store = SQLQueueStore(database, training_operations=type(self).TRAINING_OPERATIONS,
                                        lease_seconds=lease_seconds)
        self.queue = queue_store
        if self.queue.database.dialect == 'sqlite':
            from pathlib import Path
            self.path = Path(self.queue.database.engine.url.database)

    def task_kinds(self):
        """Очереди доверенных шагов для GUI; представления читаются отдельным GET API."""
        return {item['task']: item['execution_kind'] for item in self.catalogue.describe().values()
                if item['task'] is not None and item['side_effect_class'] != 'read'}

    def execution_kind(self, operation, attributes):
        """Выбор делает установленный код, не переданный пользователем номер очереди."""
        descriptor = self.catalogue.resolve(operation, attributes)
        if descriptor.side_effect_class == 'read' and descriptor.task is not None:
            raise PlannerError('TASK_READ_ONLY', 'Представление читается через GET API, без очереди вычислений')
        if descriptor.execution_kind not in {'worker', 'trainer'}:
            raise PlannerError('OPERATION_NOT_HEAVY', 'Эта операция не является worker job')
        return descriptor.execution_kind

    @contextmanager
    def connect(self):
        """Legacy local SQLite diagnostics; service code uses QueueStore methods."""
        if self.queue.database.dialect != 'sqlite':
            raise PlannerError('SQLITE_DIAGNOSTICS_ONLY', 'Для серверной очереди используйте QueueStore')
        connection = sqlite3.connect(self.path, timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def enqueue(self, project_id, operation, object_name, attributes, owner, expected_fingerprint, *,
                project_snapshot=None, revision_context=None, connection=None, selected_environment=None, model_inputs=None):
        """Зафиксировать полную исходную MSB graph под project lock до постановки в очередь."""
        if operation not in self.HEAVY_OPERATIONS:
            raise PlannerError("OPERATION_NOT_HEAVY", "Эта операция не является worker job")
        from aps_app.jobs.compute_budget import resolve_limits
        kind = self.execution_kind(operation, attributes)
        attributes = dict(attributes)
        job_id, now = uuid.uuid4().hex, utc_now()
        with self.store.lock(project_id) as root, ExitStack() as cleanup:
            if project_snapshot is None:
                project = self.store.open(project_id)
            else:
                from planner.domain import MissionProject
                project = MissionProject.from_dict(project_snapshot.to_dict())
                if project.name != project_id:
                    raise PlannerError('JOB_INPUT_CHANGED', 'Снимок относится к другому проекту')
            if project.fingerprint() != expected_fingerprint:
                raise PlannerError("REVISION_CONFLICT", "Исходный проект уже изменён")
            subject = job_subject(project, object_name)
            from planner.plugins.twin.spacecraft.soap_storage import requires_soap, pin_inputs
            raw_project = project.to_dict()
            if operation=='run_script' or model_inputs is None and not requires_soap(raw_project):
                # The job's private disk contains only declared inputs, including an explicitly empty set.
                # A script may declare its own tables, including when it prepares the next version of a spacecraft.
                model_inputs = {'soap': {}}
            from planner import MissionPlanner
            from planner.ports.operation import portable
            planner = MissionPlanner(project, plugins=self.registry.application_plugins(), artifact_store=self.store,
                                     model_inputs=model_inputs)
            cleanup.callback(planner.close)
            attributes = portable(planner.validate_request(operation, subject, attributes))
            # The request must be portable before any run directory or database row is created.
            json_bytes(attributes)
            from planner.storage.local_project_store import digest
            descriptor = planner.operation_catalogue.resolve(operation, attributes)
            contract = {'id': descriptor.id, 'schema_id': descriptor.schema_id,
                        'contract_version': descriptor.contract_version,
                        'provider_id': descriptor.provider_id, 'provider_version': descriptor.provider_version,
                        'descriptor_sha256': digest(descriptor.describe())}
            requirements = descriptor.execution_requirements(subject, attributes, context=planner)
            from aps_app.jobs.execution_receipt import require_environment
            require_environment(requirements, selected_environment[1]['digest'] if selected_environment is not None else None)
            requested = attributes.get("compute_budget")
            if operation == 'run_task':
                from planner.storage.payloads import hydrate
                task = self.registry.task(attributes['task'])
                subject = hydrate(subject, self.store, project_id)
                declared = task.submission_budget(subject, attributes)
                declared_requirements = task.execution_requirements(subject, attributes)
                if any(key in requirements and requirements[key] != value for key, value in declared_requirements.items()):
                    raise PlannerError('EXECUTION_REQUIREMENTS_INVALID', 'Провайдер изменил обязательный тип executor')
                requirements |= declared_requirements
                from aps_app.jobs.execution_receipt import validate_requirements
                validate_requirements(requirements)
                if declared is not None:
                    from aps_app.jobs.compute_budget import validate_limits
                    validate_limits(declared)
                    validate_limits(requested or {})
                    if any(key in declared and value != declared[key] for key, value in (requested or {}).items()):
                        raise PlannerError('TASK_BUDGET_CONFLICT', 'Бюджет закреплён входным протоколом')
                    requested = (requested or {}) | declared
            attributes['compute_budget'] = resolve_limits(requested, data_root=self.store.root, kind=kind)
            from aps_app.jobs.execution_receipt import admit_requirements
            admit_requirements(requirements, attributes['compute_budget'])
            if requirements.get('executor') == 'podman' and (selected_environment is None or not selected_environment[1].get('image_ref')):
                raise PlannerError('LAUNCH_ENVIRONMENT_REQUIRED', 'Изолированный job требует выбранное окружение с закреплённым образом')
            # Reject an impossible policy request before creating a run directory.
            # The queue repeats admission transactionally when it records the job.
            with (nullcontext(connection) if connection is not None else self.queue.database.transaction()) as active:
                self.queue.resources.admit(active, {'owner': owner, 'project_id': project_id}, kind,
                                           attributes['compute_budget'] | {'requirements': requirements})
            from planner.domain.jobs import JobEnvelope, artifact_references
            from planner.runtime.provenance import software_manifest
            if model_inputs is None:
                model_inputs = {'soap': pin_inputs(self.store, project_id)}
            inputs = artifact_references([raw_project, model_inputs])
            for reference in inputs:
                self.store.artifact_path(project_id, reference)
            from aps_app.jobs.environment import environment_digest, executor_manifest
            executor = executor_manifest()
            versions = environment_digest(software_manifest(planner=planner), executor)
            environment = None
            if selected_environment is not None:
                from aps_app.catalogue.manifest import verify_environment
                selection, manifest = selected_environment
                verify_environment(planner, manifest)
                reference = self.store.put_artifact(project_id, json_bytes(manifest), role='compute-environment')
                inputs.append(reference)
                environment = {'id': selection['id'], 'revision': selection['revision'],
                    'manifest_digest': manifest['digest'], 'catalog_digest': manifest['catalog_digest'],
                    'manifest_ref': reference.to_dict()}
            directory = root / "runs" / job_id
            directory.mkdir()
            atomic_json(directory / "input-project.json", raw_project)
            snapshot = self.store.put_artifact_file(project_id, directory / 'input-project.json',
                role='job-input-project', media_type='application/json')
            envelope = JobEnvelope.create(name=job_id, job_id=job_id, project_id=project_id,
                operation=operation, object_name=object_name, attributes=attributes, owner=owner,
                execution_kind=kind, execution_requirements=requirements, operation_contract=contract,
                project_fingerprint=expected_fingerprint, input_project=snapshot, input_artifacts=inputs,
                engine_digest=versions, provenance={'executor': executor, **({'model_inputs': model_inputs} if model_inputs else {}), **({'environment': environment} if environment else {}), **(
                    {'experiment_revision': revision_context} if revision_context is not None else {})},
                retry_policy='manual' if descriptor.side_effect_class == 'external' else 'recompute')
            atomic_json(directory / "request.json", envelope.to_dict())
            self.queue.insert_job({'id': job_id, 'project_id': project_id, 'operation': operation,
                'object_name': object_name, 'attributes': json_bytes(attributes).decode(), 'owner': owner,
                'status': 'QUEUED', 'requested': None, 'token': None, 'progress': '{}', 'error': None,
                'created_at': now, 'updated_at': now, 'fingerprint': expected_fingerprint,
                'result_name': None, 'pid': None}, kind,
                {'sha256': digest(envelope.to_dict()), 'idempotency_key': envelope.idempotency_key},
                connection=connection, resource_request=envelope.to_dict())
        return self.queue.get(job_id, connection=connection)

    def read_request(self, job, *, control=None):
        """Restore canonical requests and legacy snapshots without executing providers."""
        from planner.domain.jobs import JobEnvelope
        from planner.storage.local_project_store import digest
        directory = self.store.project_path(job['project_id']) / 'runs' / job['id']
        if control:
            control()
        try:
            value = json.loads((directory / 'request.json').read_text())
        except (OSError, ValueError) as error:
            raise PlannerError('JOB_ENVELOPE_INVALID', 'Не удалось прочитать сохранённый запрос') from error
        if not isinstance(value, dict):
            raise PlannerError('JOB_ENVELOPE_INVALID', 'Нужен JSON-объект запроса')
        fixed = self.queue.envelope_identity(job['id'])
        if fixed is not None:
            if digest(value) != fixed['sha256']:
                raise PlannerError('JOB_INPUT_CHANGED', 'Закреплённый конверт задания изменился')
            try:
                envelope = JobEnvelope.from_dict(value)
            except Exception as error:
                raise PlannerError('JOB_ENVELOPE_INVALID', 'Некорректный переносимый запрос') from error
            if (envelope.to_dict() != value or envelope.idempotency_key != fixed['idempotency_key']
                    or envelope.job_id != job['id'] or envelope.project_id != job['project_id']):
                raise PlannerError('JOB_ENVELOPE_INVALID', 'Конверт не соответствует записи задания')
            from aps_app.jobs.bundle import checked_digest, verify_reference
            try:
                if checked_digest(directory / 'input-project.json', control) != envelope.input_project.sha256:
                    raise PlannerError('JOB_INPUT_CHANGED', 'Исходная версия проекта изменилась')
                for reference in [envelope.input_project, *envelope.input_artifacts]:
                    if control is None:
                        self.store.artifact_path(job['project_id'], reference)
                    else:
                        verify_reference(self.store.project_path(job['project_id']), reference, control=control)
            except OSError as error:
                raise PlannerError('JOB_INPUT_MISSING', 'Исходный файл задания недоступен') from error
        elif value.get('format_id') is not None or value.get('type') is not None:
            raise PlannerError('JOB_ENVELOPE_INVALID', 'Нет закреплённой идентичности конверта')
        else:
            # Before explicit queue metadata, the migrated DB preserves the original pool.
            value.setdefault('execution_kind', job['execution_kind'])
        expected = {'operation': job['operation'], 'object_name': job['object_name'],
                    'attributes': job['attributes'], 'owner': job['owner'],
                    'project_fingerprint': job['fingerprint'], 'execution_kind': job['execution_kind']}
        if any(value.get(key) != item for key, item in expected.items()):
            raise PlannerError('JOB_INPUT_CHANGED', 'Запрос не соответствует записи задания')
        return value

    def get(self, job_id):
        """Снимок статуса без чтения больших numerical outputs."""
        return self.queue.get(job_id)

    def list(self, project_id=None, *, limit=None, offset=0):
        """Список для progress UI; credentials и исходные snapshots сюда не входят."""
        return self.queue.list(project_id, limit=limit, offset=offset)

    def claim(self, *, kind="worker", job_id=None, pool_id=None, executor='connected'):
        """Atomic assignment uses the selected backend's transaction and row locks."""
        return self.queue.claim(kind=kind, job_id=job_id, pool_id=pool_id, executor=executor)

    def index_resources(self, *, apply=False):
        """Backfill only verified portable requests; preserve the old request and project."""
        from aps_app.jobs.resources import request_resources
        results = []
        for job in self.list():
            if job['status'] not in {'QUEUED', 'WAITING_RESOURCE', 'PAUSED'}:
                continue
            try:
                request = self.read_request(job)
                if request.get('format_id') != 'job-request-1.0':
                    raise PlannerError('RESOURCE_REQUEST_LEGACY', 'Нужна новая подача legacy запроса с JobEnvelope')
                bound = request_resources(request)
                if apply:
                    self.queue.record_resource_request(job['id'], request)
                results.append({'job_id': job['id'], 'status': 'indexed' if apply else 'verified', **bound})
            except (PlannerError, ValueError, KeyError, OSError) as error:
                results.append({'job_id': job['id'], 'status': 'error', 'error': str(error)})
        return results

    def update(self, job_id, token, **changes):
        """Только владелец claim изменяет worker поля; SQL имена имеют allowlist."""
        self.queue.update(job_id, token, changes)

    def publication_guard(self, job_id, token, **options):
        return self.queue.publication_guard(job_id, token, **options)

    def acknowledge_publication(self, job_id, token, *, result_name):
        """Only reconciliation of a verified durable RunManifest calls this method."""
        self.queue.update(job_id, token, {'status': 'COMPLETE', 'error': None, 'result_name': result_name},
                          allow_expired=True)

    def request(self, job_id, action, *, connection=None, expected_version=None):
        """Pause/отмена кооперативны; resume использует исходный snapshot и checkpoint."""
        job = self.queue.get(job_id, connection=connection)
        if expected_version is not None and job['version'] != expected_version:
            raise PlannerError('JOB_VERSION_CONFLICT', 'Состояние задания уже изменилось', current_version=job['version'])
        if action == "resume" and job["status"] == "PAUSED":
            from aps_app.jobs.compute_budget import resolve_limits
            kind = job['execution_kind']
            # Отказ не меняет PAUSED/snapshot/checkpoint. Worker повторяет
            # проверку непосредственно перед Popen на случай смены capacity.
            resolve_limits(job["attributes"].get("compute_budget"), data_root=self.store.root,
                           kind=kind, snapshot=True)
            changes = ("QUEUED", None)
        elif action in ("pause", "cancel") and job["status"] in ("RUNNING", "QUEUED", "WAITING_RESOURCE"):
            changes = (job["status"] if job["status"] == "RUNNING" else ("PAUSED" if action == "pause" else "CANCELLED"), action)
        else:
            raise PlannerError("JOB_TRANSITION_INVALID", "Переход статуса задания недопустим")
        self.queue.transition(job_id, job['status'], *changes, connection=connection, expected_version=expected_version)
        return self.queue.get(job_id, connection=connection)
