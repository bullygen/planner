"""Durable job index в SQLite; источником расчёта остаётся immutable file snapshot."""

import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone

from mission_planner.errors import PlannerError
from mission_planner.storage.local_project_store import atomic_json, json_bytes


def utc_now():
    """Единый timezone-aware timestamp для manifest, audit и job transitions."""
    return datetime.now(timezone.utc).isoformat()


class JobManager:
    """Atomic claim и управление pause/cancel; server не выполняет heavy operations."""

    TRAINING_OPERATIONS = {"train", "dataset", "benchmark", "generate_training_instances", "solve_teacher", "perturb_plans",
                           "select_simulation_batch", "simulate_training", "run_science_generator", "build_dataset", "register_model", "promote_model",
                           "collect_model_plans", "merge_datasets", "dataset_aggregation"}
    HEAVY_OPERATIONS = {"run_task", "prepare_optimization", "instantiate_routine", "evaluate", "optimize", "assess", "simulate", "schedule", "repair", "check", "synthesize", "infer", "propose"} | TRAINING_OPERATIONS

    def __init__(self, store, *, plugins=None):
        self.store = store
        from mission_planner.app.registry import EngineRegistry
        self.registry = EngineRegistry(plugins=plugins)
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
            names = sorted(self.TRAINING_OPERATIONS)
            # Старые run_task работали в worker. Восстанавливаем прежнее
            # назначение также для записей, добавленных старой версией после отката.
            connection.execute("INSERT INTO job_execution SELECT id, CASE WHEN operation IN (" +
                               ','.join('?' for _ in names) + ") THEN 'trainer' ELSE 'worker' END FROM jobs "
                               "WHERE id NOT IN (SELECT job_id FROM job_execution)", names)
            connection.execute('CREATE INDEX IF NOT EXISTS jobs_dispatch ON jobs(status, created_at)')

    def task_kinds(self):
        """Очереди доверенных шагов для GUI; представления читаются отдельным GET API."""
        return {name: task['execution_kind'] for name, task in self.registry.describe_tasks().items()
                if not task['read_only']}

    def execution_kind(self, operation, attributes):
        """Выбор делает установленный код, не переданный пользователем номер очереди."""
        if operation == 'run_task':
            name = attributes.get('task')
            if not isinstance(name, str) or not name:
                raise PlannerError('TASK_REQUIRED', 'Выберите зарегистрированный шаг сценария')
            task = self.registry.task(name)
            if task.READ_ONLY:
                raise PlannerError('TASK_READ_ONLY', 'Представление читается через GET API, без очереди вычислений')
            return task.EXECUTION_KIND
        return 'trainer' if operation in self.TRAINING_OPERATIONS else 'worker'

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
        with self.store.lock(project_id) as root:
            project = self.store.open(project_id)
            if project.fingerprint() != expected_fingerprint:
                raise PlannerError("REVISION_CONFLICT", "Исходный проект уже изменён")
            subject = project.get_item(object_name)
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
            directory = root / "runs" / job_id
            directory.mkdir()
            atomic_json(directory / "input-project.json", project.to_dict())
            atomic_json(directory / "request.json", {"operation": operation, "object_name": object_name,
                                                       "attributes": attributes, "owner": owner,
                                                       "execution_kind": kind,
                                                       "execution_requirements": requirements,
                                                       "project_fingerprint": expected_fingerprint})
            with self.connect() as connection:
                connection.execute("INSERT INTO jobs VALUES (?,?,?,?,?,?,?,NULL,NULL,?,NULL,?,?,?,NULL,NULL)",
                                   (job_id, project_id, operation, object_name, json_bytes(attributes).decode(), owner,
                                    "QUEUED", "{}", now, now, expected_fingerprint))
                connection.execute('INSERT INTO job_execution VALUES (?,?)', (job_id, kind))
        return self.get(job_id)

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
