"""Durable job index в SQLite; источником расчёта остаётся immutable file snapshot."""

import json
import sqlite3
import uuid
from contextlib import ExitStack, contextmanager
from datetime import UTC, datetime
from typing import ClassVar

from mission_planner.errors import PlannerError
from mission_planner.storage.local_project_store import atomic_json, json_bytes


def _standard_queues():
    """Compatibility names and legacy database migration derive from the shared contracts."""
    from mission_planner.operations.contracts import planning_contracts
    from mission_planner.plugins.training.core.contracts import operation_contracts
    return {item.operation: item.execution_kind for item in (*planning_contracts(), *operation_contracts())}


def utc_now():
    """Единый timezone-aware timestamp для manifest, audit и job transitions."""
    return datetime.now(UTC).isoformat()


def job_subject(project, object_name):
    """An empty address explicitly selects the project; existing item names keep their meaning."""
    return project if object_name == '' else project.get_item(object_name)


class JobManager:
    """Atomic claim и управление pause/cancel; server не выполняет heavy operations."""

    TRAINING_OPERATIONS: ClassVar = {name for name, kind in _standard_queues().items() if kind == 'trainer'}
    HEAVY_OPERATIONS: ClassVar = {name for name, kind in _standard_queues().items() if kind in {'worker', 'trainer'}}

    def __init__(self, store, *, plugins=None):
        self.store = store
        from mission_planner.app.registry import EngineRegistry
        self.registry = EngineRegistry(plugins=plugins)
        from mission_planner.app.manipulator import MissionPlanner
        from mission_planner.app.operation_catalogue import assemble_operations
        _, self.catalogue = assemble_operations(self.registry.application_plugins(), MissionPlanner.operation_implementations())
        descriptors = self.catalogue.describe().values()
        self.HEAVY_OPERATIONS = {item['operation'] for item in descriptors if item['execution_kind'] in {'worker', 'trainer'}}
        self.TRAINING_OPERATIONS = {item['operation'] for item in descriptors
                                    if item['task'] is None and item['execution_kind'] == 'trainer'}
        self.path = store.root / "system" / "jobs.sqlite"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute("""CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY, project_id TEXT NOT NULL, operation TEXT NOT NULL,
                object_name TEXT NOT NULL, attributes TEXT NOT NULL, owner TEXT NOT NULL,
                status TEXT NOT NULL, requested TEXT, token TEXT, progress TEXT NOT NULL,
                error TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                fingerprint TEXT NOT NULL, result_name TEXT, pid INTEGER)""")
            # Отдельная таблица сохраняет совместимость прежнего INSERT в jobs
            # при откате image. Запись задания и его очереди атомарна.
            connection.execute("""CREATE TABLE IF NOT EXISTS job_execution (
                job_id TEXT PRIMARY KEY, execution_kind TEXT NOT NULL CHECK(execution_kind IN ('worker','trainer')))""")
            connection.execute("""CREATE TABLE IF NOT EXISTS job_envelopes (
                job_id TEXT PRIMARY KEY, sha256 TEXT NOT NULL, idempotency_key TEXT NOT NULL)""")
            names = sorted(type(self).TRAINING_OPERATIONS)
            # Старые run_task работали в worker. Восстанавливаем прежнее
            # назначение также для записей, добавленных старой версией после отката.
            connection.execute("INSERT INTO job_execution SELECT id, CASE WHEN operation IN (" +
                               ','.join('?' for _ in names) + ") THEN 'trainer' ELSE 'worker' END FROM jobs "
                               "WHERE id NOT IN (SELECT job_id FROM job_execution)", names)
            connection.execute('CREATE INDEX IF NOT EXISTS jobs_dispatch ON jobs(status, created_at)')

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
        """Короткие транзакции; WAL index можно восстановить из manifests."""
        connection = sqlite3.connect(self.path, timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def enqueue(self, project_id, operation, object_name, attributes, owner, expected_fingerprint):
        """Зафиксировать полную исходную MSB graph под project lock до постановки в очередь."""
        if operation not in self.HEAVY_OPERATIONS:
            raise PlannerError("OPERATION_NOT_HEAVY", "Эта операция не является worker job")
        from mission_planner.app.compute_budget import resolve_limits
        kind = self.execution_kind(operation, attributes)
        attributes = dict(attributes)
        job_id, now = uuid.uuid4().hex, utc_now()
        with self.store.lock(project_id) as root, ExitStack() as cleanup:
            project = self.store.open(project_id)
            if project.fingerprint() != expected_fingerprint:
                raise PlannerError("REVISION_CONFLICT", "Исходный проект уже изменён")
            subject = job_subject(project, object_name)
            from mission_planner.app.manipulator import MissionPlanner
            from mission_planner.ports.operation import portable
            planner = MissionPlanner(project, plugins=self.registry.application_plugins(), artifact_store=self.store)
            cleanup.callback(planner.close)
            attributes = portable(planner.validate_request(operation, subject, attributes))
            # The request must be portable before any run directory or database row is created.
            json_bytes(attributes)
            from mission_planner.storage.local_project_store import digest
            descriptor = planner.operation_catalogue.resolve(operation, attributes)
            contract = {'id': descriptor.id, 'schema_id': descriptor.schema_id,
                        'contract_version': descriptor.contract_version,
                        'provider_id': descriptor.provider_id, 'provider_version': descriptor.provider_version,
                        'descriptor_sha256': digest(descriptor.describe())}
            requirements = {}
            requested = attributes.get("compute_budget")
            if operation == 'run_task':
                from mission_planner.storage.payloads import hydrate
                task = self.registry.task(attributes['task'])
                subject = hydrate(subject, self.store, project_id)
                declared = task.submission_budget(subject, attributes)
                requirements = task.execution_requirements(subject, attributes)
                from mission_planner.app.execution_receipt import validate_requirements
                validate_requirements(requirements)
                if declared is not None:
                    from mission_planner.app.compute_budget import validate_limits
                    validate_limits(declared)
                    validate_limits(requested or {})
                    if any(key in declared and value != declared[key] for key, value in (requested or {}).items()):
                        raise PlannerError('TASK_BUDGET_CONFLICT', 'Бюджет закреплён входным протоколом')
                    requested = (requested or {}) | declared
            attributes['compute_budget'] = resolve_limits(requested, data_root=self.store.root, kind=kind)
            from mission_planner.app.execution_receipt import admit_requirements
            admit_requirements(requirements, attributes['compute_budget'])
            from mission_planner.app.provenance import software_manifest
            from mission_planner.domain.jobs import JobEnvelope, artifact_references
            inputs = artifact_references(project.to_dict())
            for reference in inputs:
                self.store.artifact_path(project_id, reference)
            versions = digest(software_manifest(planner=planner))
            directory = root / "runs" / job_id
            directory.mkdir()
            atomic_json(directory / "input-project.json", project.to_dict())
            snapshot = self.store.put_artifact_file(project_id, directory / 'input-project.json',
                role='job-input-project', media_type='application/json')
            envelope = JobEnvelope.create(name=job_id, job_id=job_id, project_id=project_id,
                operation=operation, object_name=object_name, attributes=attributes, owner=owner,
                execution_kind=kind, execution_requirements=requirements, operation_contract=contract,
                project_fingerprint=expected_fingerprint, input_project=snapshot, input_artifacts=inputs,
                engine_digest=versions,
                retry_policy='manual' if descriptor.side_effect_class == 'external' else 'recompute')
            atomic_json(directory / "request.json", envelope.to_dict())
            with self.connect() as connection:
                connection.execute("INSERT INTO jobs VALUES (?,?,?,?,?,?,?,NULL,NULL,?,NULL,?,?,?,NULL,NULL)",
                                   (job_id, project_id, operation, object_name, json_bytes(attributes).decode(), owner,
                                    "QUEUED", "{}", now, now, expected_fingerprint))
                connection.execute('INSERT INTO job_execution VALUES (?,?)', (job_id, kind))
                connection.execute('INSERT INTO job_envelopes VALUES (?,?,?)',
                                   (job_id, digest(envelope.to_dict()), envelope.idempotency_key))
        return self.get(job_id)

    def read_request(self, job):
        """Restore canonical requests and legacy snapshots without executing providers."""
        from mission_planner.domain.jobs import JobEnvelope
        from mission_planner.storage.local_project_store import digest
        directory = self.store.project_path(job['project_id']) / 'runs' / job['id']
        try:
            value = json.loads((directory / 'request.json').read_text())
        except (OSError, ValueError) as error:
            raise PlannerError('JOB_ENVELOPE_INVALID', 'Не удалось прочитать сохранённый запрос') from error
        if not isinstance(value, dict):
            raise PlannerError('JOB_ENVELOPE_INVALID', 'Нужен JSON-объект запроса')
        with self.connect() as connection:
            fixed = connection.execute('SELECT * FROM job_envelopes WHERE job_id=?', (job['id'],)).fetchone()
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
            from mission_planner.storage.local_project_store import file_digest
            try:
                if file_digest(directory / 'input-project.json') != envelope.input_project.sha256:
                    raise PlannerError('JOB_INPUT_CHANGED', 'Исходная версия проекта изменилась')
                for reference in [envelope.input_project, *envelope.input_artifacts]:
                    self.store.artifact_path(job['project_id'], reference)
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
        with self.connect() as connection:
            row = connection.execute("SELECT jobs.*, job_execution.execution_kind FROM jobs "
                                     "JOIN job_execution ON jobs.id=job_execution.job_id WHERE jobs.id=?", (job_id,)).fetchone()
        if row is None:
            raise PlannerError("JOB_NOT_FOUND", "Задание не найдено")
        result = dict(row)
        for key in ("attributes", "progress"):
            result[key] = json.loads(result[key])
        return result

    def list(self, project_id=None):
        """Список для progress UI; credentials и исходные snapshots сюда не входят."""
        with self.connect() as connection:
            rows = connection.execute("SELECT id FROM jobs WHERE (? IS NULL OR project_id=?) ORDER BY created_at DESC",
                                      (project_id, project_id)).fetchall()
        return [self.get(row["id"]) for row in rows]

    def claim(self, *, kind="worker", job_id=None):
        """BEGIN IMMEDIATE исключает двойное выполнение двумя worker процессами."""
        if kind not in ('worker', 'trainer'):
            raise PlannerError('JOB_KIND_INVALID', 'Неизвестная очередь вычислений')
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            names = [kind]
            clause = "job_execution.execution_kind=?"
            if job_id is not None:
                clause += " AND jobs.id=?"
                names.append(job_id)
            row = connection.execute("SELECT jobs.id FROM jobs JOIN job_execution ON jobs.id=job_execution.job_id "
                                     f"WHERE jobs.status='QUEUED' AND {clause} ORDER BY jobs.created_at LIMIT 1", names).fetchone()
            if row is None:
                return None
            token = uuid.uuid4().hex
            connection.execute("UPDATE jobs SET status='RUNNING',token=?,requested=NULL,updated_at=? WHERE id=?",
                               (token, utc_now(), row["id"]))
        return self.get(row["id"])

    def update(self, job_id, token, **changes):
        """Только владелец claim изменяет worker поля; SQL имена имеют allowlist."""
        if not changes or set(changes) - {"status", "progress", "error", "result_name", "pid"}:
            raise PlannerError("JOB_UPDATE_INVALID", "Недопустимые поля worker update")
        changes["updated_at"] = utc_now()
        if "progress" in changes:
            changes["progress"] = json_bytes(changes["progress"]).decode()
        with self.connect() as connection:
            cursor = connection.execute("UPDATE jobs SET " + ",".join(f"{key}=?" for key in changes) + " WHERE id=? AND token=?",
                                        (*changes.values(), job_id, token))
            if cursor.rowcount != 1:
                raise PlannerError("JOB_CLAIM_LOST", "Worker больше не владеет заданием")

    def request(self, job_id, action):
        """Pause/отмена кооперативны; resume использует исходный snapshot и checkpoint."""
        job = self.get(job_id)
        if action == "resume" and job["status"] == "PAUSED":
            from mission_planner.app.compute_budget import resolve_limits
            kind = job['execution_kind']
            # Отказ не меняет PAUSED/snapshot/checkpoint. Worker повторяет
            # проверку непосредственно перед Popen на случай смены capacity.
            resolve_limits(job["attributes"].get("compute_budget"), data_root=self.store.root,
                           kind=kind, snapshot=True)
            changes = ("QUEUED", None)
        elif action in ("pause", "cancel") and job["status"] in ("RUNNING", "QUEUED"):
            changes = (job["status"] if job["status"] == "RUNNING" else ("PAUSED" if action == "pause" else "CANCELLED"), action)
        else:
            raise PlannerError("JOB_TRANSITION_INVALID", "Переход статуса задания недопустим")
        with self.connect() as connection:
            cursor = connection.execute("UPDATE jobs SET status=?,requested=?,updated_at=? WHERE id=? AND status=?",
                                        (*changes, utc_now(), job_id, job["status"]))
            if cursor.rowcount != 1:
                raise PlannerError("JOB_TRANSITION_INVALID", "Статус задания уже изменился")
        return self.get(job_id)
