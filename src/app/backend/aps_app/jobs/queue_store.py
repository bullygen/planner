"""One queue repository contract, backed by SQLite or PostgreSQL transactions.

The queue indexes immutable JobEnvelope files. It does not execute MSB or own
physical objects. Expiry never implies that the old executor has stopped.
"""

import json
import math
import time
import uuid
from contextlib import contextmanager, nullcontext
from datetime import UTC, datetime
from typing import Protocol

from sqlalchemy import case, exists, insert, select, update

from aps_app.db.database import Database
from aps_app.db.schema import job_envelopes, job_execution, job_leases, jobs
from planner.errors import PlannerError
from planner.storage.local_project_store import json_bytes

STATES = frozenset({'QUEUED', 'WAITING_RESOURCE', 'RUNNING', 'PAUSED', 'CANCELLED',
                    'COMPLETE', 'FAILED', 'UNKNOWN_EXTERNAL_OUTCOME'})


class QueueStore(Protocol):
    database: Database
    def insert_job(self, record, kind, envelope=None, *, connection=None): ...
    def get(self, job_id, *, connection=None): ...
    def list(self, project_id=None, *, limit=None, offset=0): ...
    def claim(self, *, kind='worker', job_id=None): ...
    def update(self, job_id, token, changes, *, allow_expired=False): ...
    def transition(self, job_id, expected_status, status, requested, *, connection=None, expected_version=None): ...
    def envelope_identity(self, job_id): ...
    def check_claim(self, job_id, token, *, generation=None): ...
    def publication_guard(self, job_id, token, *, generation=None, allow_expired=False, allow_terminal=False): ...


class SQLQueueStore:
    def __init__(self, database, *, training_operations=(), clock=time.time, lease_seconds=30.):
        if not isinstance(database, Database):
            raise TypeError('QueueStore requires the application Database')
        if type(lease_seconds) not in (int, float) or not math.isfinite(lease_seconds) or lease_seconds <= 0:
            raise PlannerError('JOB_LEASE_INVALID', 'Нужен положительный конечный срок lease')
        self.database, self.clock, self.lease_seconds = database, clock, float(lease_seconds)
        with database.transaction(write=True) as connection:
            # Add queue metadata for jobs saved by an older release. Never
            # reinterpret an already recorded trainer/worker assignment.
            missing = select(jobs.c.id, case((jobs.c.operation.in_(tuple(training_operations)), 'trainer'),
                                            else_='worker')).where(~exists().where(job_execution.c.job_id == jobs.c.id))
            connection.execute(insert(job_execution).from_select(['job_id', 'execution_kind'], missing))

    def _stamp(self):
        return datetime.fromtimestamp(self.clock(), UTC).isoformat()

    @staticmethod
    def _decode(row):
        result = dict(row)
        for key in ('attributes', 'progress'):
            result[key] = json.loads(result[key])
        result['fencing_token'] = result.get('fencing_token') or 0
        return result

    @staticmethod
    def _query():
        return select(jobs, job_execution.c.execution_kind, job_execution.c.version,
                      job_leases.c.generation.label('fencing_token'), job_leases.c.deadline.label('lease_expires_at')).select_from(
            jobs.join(job_execution, jobs.c.id == job_execution.c.job_id).outerjoin(job_leases, jobs.c.id == job_leases.c.job_id))

    def insert_job(self, record, kind, envelope=None, *, connection=None):
        if kind not in {'worker', 'trainer'} or record['status'] != 'QUEUED':
            raise PlannerError('JOB_KIND_INVALID', 'Некорректная начальная очередь задания')
        with (nullcontext(connection) if connection is not None else self.database.transaction(write=True)) as active:
            active.execute(insert(jobs).values(**record))
            active.execute(insert(job_execution).values(job_id=record['id'], execution_kind=kind))
            if envelope is not None:
                active.execute(insert(job_envelopes).values(job_id=record['id'], **envelope))

    def envelope_identity(self, job_id):
        with self.database.transaction() as connection:
            row = connection.execute(select(job_envelopes).where(job_envelopes.c.job_id == job_id)).mappings().first()
            return dict(row) if row is not None else None

    def get(self, job_id, *, connection=None):
        with (nullcontext(connection) if connection is not None else self.database.transaction()) as active:
            row = active.execute(self._query().where(jobs.c.id == job_id)).mappings().first()
            if row is None:
                raise PlannerError('JOB_NOT_FOUND', 'Задание не найдено')
            return self._decode(row)

    def list(self, project_id=None, *, limit=None, offset=0):
        query = self._query().order_by(jobs.c.created_at.desc(), jobs.c.id)
        if project_id is not None:
            query = query.where(jobs.c.project_id == project_id)
        if limit is not None:
            if type(limit) is not int or not 1 <= limit <= 1000 or type(offset) is not int or offset < 0:
                raise PlannerError('PAGE_INVALID', 'Нужна ограниченная страница очереди')
            query = query.limit(limit).offset(offset)
        with self.database.transaction() as connection:
            return [self._decode(row) for row in connection.execute(query).mappings()]

    def claim(self, *, kind='worker', job_id=None):
        if kind not in {'worker', 'trainer'}:
            raise PlannerError('JOB_KIND_INVALID', 'Неизвестная очередь вычислений')
        with self.database.transaction(write=True) as connection:
            query = select(jobs.c.id).join(job_execution, jobs.c.id == job_execution.c.job_id).where(
                jobs.c.status == 'QUEUED', job_execution.c.execution_kind == kind).order_by(jobs.c.created_at, jobs.c.id).limit(1)
            if job_id is not None:
                query = query.where(jobs.c.id == job_id)
            if self.database.dialect == 'postgresql':
                query = query.with_for_update(of=jobs, skip_locked=True)
            selected = connection.execute(query).scalar_one_or_none()
            if selected is None:
                return None
            lease = connection.execute(select(job_leases).where(job_leases.c.job_id == selected)).mappings().first()
            now = self.clock()
            values = {'generation': lease['generation'] + 1 if lease else 1,
                      'deadline': now + self.lease_seconds, 'heartbeat': now}
            if lease is None:
                connection.execute(insert(job_leases).values(job_id=selected, **values))
            else:
                connection.execute(update(job_leases).where(job_leases.c.job_id == selected).values(**values))
            connection.execute(update(jobs).where(jobs.c.id == selected, jobs.c.status == 'QUEUED').values(
                status='RUNNING', token=uuid.uuid4().hex, requested=None, updated_at=self._stamp()))
            self._changed(connection, selected, 'RUNNING', None)
        return self.get(selected)

    def _locked(self, connection, job_id):
        query = select(jobs).where(jobs.c.id == job_id)
        if self.database.dialect == 'postgresql':
            query = query.with_for_update()
        row = connection.execute(query).mappings().first()
        if row is None:
            raise PlannerError('JOB_NOT_FOUND', 'Задание не найдено')
        lease = connection.execute(select(job_leases).where(job_leases.c.job_id == job_id)).mappings().first()
        return row, lease

    @staticmethod
    def _changed(connection, job_id, status, requested):
        connection.execute(update(job_execution).where(job_execution.c.job_id == job_id).values(
            version=job_execution.c.version + 1))
        version = connection.execute(select(job_execution.c.version).where(job_execution.c.job_id == job_id)).scalar_one()
        from aps_app.projects.events import notify_job
        notify_job(connection, job_id, version, status, requested)

    def _owner(self, row, lease, token, *, generation=None, allow_expired=False):
        if not token or row['token'] != token or (generation is not None and
                generation != (lease['generation'] if lease is not None else 0)):
            raise PlannerError('JOB_CLAIM_LOST', 'Worker больше не владеет заданием')
        if not allow_expired and lease is not None and lease['deadline'] is not None and lease['deadline'] <= self.clock():
            raise PlannerError('JOB_LEASE_EXPIRED', 'Lease истёк; сначала подтвердите остановку executor')

    def check_claim(self, job_id, token, *, generation=None):
        state = self.get(job_id)
        lease = ({'generation': state['fencing_token'], 'deadline': state['lease_expires_at']}
                 if state['lease_expires_at'] is not None else None)
        self._owner(state, lease, token, generation=generation)
        if state['status'] != 'RUNNING':
            raise PlannerError('JOB_CLAIM_LOST', 'Задание больше не исполняется этим worker')
        return state

    @contextmanager
    def publication_guard(self, job_id, token, *, generation=None, allow_expired=False, allow_terminal=False):
        with self.database.transaction(write=True) as connection:
            row, lease = self._locked(connection, job_id)
            self._owner(row, lease, token, generation=generation, allow_expired=allow_expired)
            if row['status'] != 'RUNNING' and (not allow_terminal or row['status'] in {'QUEUED', 'WAITING_RESOURCE'}):
                raise PlannerError('JOB_CLAIM_LOST', 'Задание больше не исполняется этим worker')
            yield dict(row) | {'fencing_token': lease['generation'] if lease else 0}

    def update(self, job_id, token, changes, *, allow_expired=False):
        changes = dict(changes)
        if not changes or set(changes) - {'status', 'progress', 'error', 'result_name', 'pid'}:
            raise PlannerError('JOB_UPDATE_INVALID', 'Недопустимые поля worker update')
        if 'status' in changes and changes['status'] not in STATES:
            raise PlannerError('JOB_UPDATE_INVALID', 'Неизвестное состояние задания')
        if 'progress' in changes:
            changes['progress'] = json_bytes(changes['progress']).decode()
        with self.database.transaction(write=True) as connection:
            row, lease = self._locked(connection, job_id)
            self._owner(row, lease, token, allow_expired=allow_expired)
            connection.execute(update(jobs).where(jobs.c.id == job_id).values(**changes, updated_at=self._stamp()))
            if any(key in changes and changes[key] != row[key] for key in ('status', 'error', 'result_name')):
                self._changed(connection, job_id, changes.get('status', row['status']), row['requested'])
            if lease is not None and changes.get('status', row['status']) == 'RUNNING':
                connection.execute(update(job_leases).where(job_leases.c.job_id == job_id).values(
                    heartbeat=self.clock(), deadline=self.clock() + self.lease_seconds))

    def transition(self, job_id, expected_status, status, requested, *, connection=None, expected_version=None):
        if status not in STATES or requested not in {None, 'pause', 'cancel'}:
            raise PlannerError('JOB_TRANSITION_INVALID', 'Некорректный переход очереди')
        with (nullcontext(connection) if connection is not None else self.database.transaction(write=True)) as active:
            row, _ = self._locked(active, job_id)
            version = active.execute(select(job_execution.c.version).where(job_execution.c.job_id == job_id)).scalar_one()
            if expected_version is not None and expected_version != version:
                raise PlannerError('JOB_VERSION_CONFLICT', 'Состояние задания уже изменилось', current_version=version)
            if row['status'] != expected_status:
                raise PlannerError('JOB_TRANSITION_INVALID', 'Статус задания уже изменился')
            active.execute(update(jobs).where(jobs.c.id == job_id).values(
                status=status, requested=requested, updated_at=self._stamp()))
            if row['status'] != status or row['requested'] != requested:
                self._changed(active, job_id, status, requested)

    def expired(self):
        query = self._query().where(jobs.c.status == 'RUNNING', job_leases.c.deadline <= self.clock())
        with self.database.transaction() as connection:
            return [self._decode(row) for row in connection.execute(query).mappings()]

    def recover_stopped(self, job_id, token, generation, *, executor_stopped, external_outcome_unknown=False):
        if executor_stopped is not True:
            raise PlannerError('JOB_EXECUTOR_NOT_STOPPED', 'Истечение lease не подтверждает остановку процесса')
        with self.database.transaction(write=True) as connection:
            row, lease = self._locked(connection, job_id)
            self._owner(row, lease, token, generation=generation, allow_expired=True)
            if row['status'] != 'RUNNING':
                raise PlannerError('JOB_TRANSITION_INVALID', 'Восстанавливается только исполнявшееся задание')
            connection.execute(update(jobs).where(jobs.c.id == job_id).values(
                status='UNKNOWN_EXTERNAL_OUTCOME' if external_outcome_unknown else 'PAUSED',
                requested=None, pid=None, updated_at=self._stamp()))
            self._changed(connection, job_id, 'UNKNOWN_EXTERNAL_OUTCOME' if external_outcome_unknown else 'PAUSED', None)
        return self.get(job_id)
