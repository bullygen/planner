"""CPU/RAM admission in the existing queue; accounting is separate from hard limits."""

import json
import re

from sqlalchemy import func, insert, select, update

from aps_app.db.schema import (
    job_leases,
    job_resource_requests,
    jobs,
    resource_control,
    resource_pools,
    resource_quotas,
    resource_reservations,
)
from aps_app.jobs import CONTAINER_EXECUTORS, WORKER_EXECUTORS, executor_matches
from planner.errors import PlannerError, error_code
from planner.domain.content import digest, json_bytes


def encoded(value):
    return json_bytes(value).decode()


def validate_capacity(value):
    if (not isinstance(value, dict) or set(value) != {'cpu_count', 'rss_bytes', 'max_jobs'}
            or any(type(number) is not int or not 0 < number < 2**63 for number in value.values())):
        raise PlannerError('RESOURCE_POLICY_INVALID', 'Нужны положительные целые cpu_count, rss_bytes и max_jobs')
    return dict(value)


def request_resources(request):
    """A small SQL index of the pinned envelope, never a replacement for that envelope."""
    from planner.runtime.compute_budget import resolve_limits
    limits = resolve_limits(request['attributes']['compute_budget'], snapshot=True)
    from aps_app.jobs.execution.receipt import validate_requirements
    validate_requirements(request.get('execution_requirements', {}))
    values = validate_capacity({'cpu_count': int(limits['cpu_count']), 'rss_bytes': int(limits['rss_bytes']), 'max_jobs': 1})
    return {'cpu_count': values['cpu_count'], 'rss_bytes': values['rss_bytes'],
        'engine_digest': request.get('engine_digest'), 'requirements': request.get('execution_requirements', {}),
        'request_sha256': digest(request)}


class ResourceStore:
    def __init__(self, database):
        self.database = database

    def lock(self, connection):
        # One short service lock serializes pool-wide and cross-pool user quotas.
        # Lock order: resource_control, then job row. Publication never acquires this lock.
        query = select(resource_control.c.id).where(resource_control.c.id == 1)
        if self.database.dialect == 'postgresql':
            query = query.with_for_update()
        connection.execute(query).scalar_one()

    @staticmethod
    def _pool(row):
        return dict(row) | {'enabled': bool(row['enabled']),
            **{key: json.loads(row[key]) for key in ('capacity', 'kinds', 'environments')}}

    @staticmethod
    def usage(connection, *conditions):
        table = resource_reservations
        row = connection.execute(select(func.coalesce(func.sum(table.c.cpu_count), 0),
            func.coalesce(func.sum(table.c.rss_bytes), 0), func.count()).where(
                table.c.released_at.is_(None), *conditions)).one()
        return dict(zip(('cpu_count', 'rss_bytes', 'max_jobs'), row, strict=True))

    def snapshot(self):
        with self.database.transaction() as connection:
            pools = [self._pool(row) for row in connection.execute(select(resource_pools).order_by(resource_pools.c.id)).mappings()]
            for pool in pools:
                pool['reserved'] = self.usage(connection, resource_reservations.c.pool_id == pool['id'])
            quotas = [dict(row) | {'capacity': json.loads(row['capacity'])}
                      for row in connection.execute(select(resource_quotas)).mappings()]
        return {'pools': pools, 'quotas': quotas, 'accounting': 'CPU/RAM reservations, not cgroup enforcement',
                'disk_reservations': 'not_implemented', 'gpu_reservations': 'not_implemented'}

    def configure_pool(self, pool_id, *, capacity: dict, expected_revision=0, enabled=True,
                       kinds=('worker', 'trainer'), environments=None, executor=None):
        if not isinstance(pool_id, str) or not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}', pool_id):
            raise PlannerError('RESOURCE_POLICY_INVALID', 'Некорректный ID пула')
        values = validate_capacity(capacity)
        if (executor not in (None, 'process', *CONTAINER_EXECUTORS) or type(enabled) is not bool or type(expected_revision) is not int or expected_revision < 0
                or not isinstance(kinds, (list, tuple)) or not kinds or set(kinds) - {'worker', 'trainer'}
                or len(kinds) != len(set(kinds)) or environments is not None and
                (not isinstance(environments, list) or any(not isinstance(item, str) or not re.fullmatch('[a-f0-9]{64}', item)
                                                         for item in environments))):
            raise PlannerError('RESOURCE_POLICY_INVALID', 'Некорректные параметры пула')
        with self.database.transaction(write=True) as connection:
            self.lock(connection)
            row = connection.execute(select(resource_pools).where(resource_pools.c.id == pool_id)).mappings().first()
            if (row['revision'] if row else 0) != expected_revision:
                raise PlannerError('RESOURCE_REVISION_CONFLICT', 'Политика ресурсов уже изменена')
            # A pre-migration executor cannot disappear from capacity accounting.
            unmanaged = select(jobs.c.id).join(job_leases, jobs.c.id == job_leases.c.job_id).where(
                job_leases.c.executor_stopped_at.is_(None), ~select(resource_reservations.c.job_id).where(
                resource_reservations.c.job_id == jobs.c.id, resource_reservations.c.released_at.is_(None)).exists()).limit(1)
            if connection.execute(unmanaged).first():
                raise PlannerError('RESOURCE_MIGRATION_REQUIRED', 'Сначала подтвердите остановку прежних attempts без reservation')
            usage = self.usage(connection, resource_reservations.c.pool_id == pool_id)
            executor = executor or (row['executor'] if row else 'process')
            if row and row['executor'] != executor and usage['max_jobs']:
                raise PlannerError('RESOURCE_CAPACITY_IN_USE', 'Нельзя менять тип executor при действующих reservations')
            if any(usage[key] > value for key, value in values.items()):
                raise PlannerError('RESOURCE_CAPACITY_IN_USE', 'Нельзя уменьшить пул ниже действующих reservations')
            payload = {'revision': expected_revision + 1, 'enabled': int(enabled), 'capacity': encoded(values),
                       'kinds': encoded(sorted(kinds)), 'environments': encoded(environments), 'executor': executor}
            if row:
                connection.execute(update(resource_pools).where(resource_pools.c.id == pool_id).values(**payload))
            else:
                connection.execute(insert(resource_pools).values(id=pool_id, **payload))
        return {'id': pool_id, **payload, 'capacity': values, 'enabled': enabled,
                'kinds': list(kinds), 'environments': environments}

    def configure_quota(self, scope, subject, *, capacity: dict, expected_revision=0):
        values = validate_capacity(capacity)
        if (scope not in {'user', 'project'} or not isinstance(subject, str) or not subject
                or type(expected_revision) is not int or expected_revision < 0):
            raise PlannerError('RESOURCE_POLICY_INVALID', 'Квота принадлежит пользователю или проекту')
        with self.database.transaction(write=True) as connection:
            self.lock(connection)
            condition = (resource_quotas.c.scope == scope) & (resource_quotas.c.subject == subject)
            if connection.execute(select(resource_pools.c.id).limit(1)).first() is None:
                raise PlannerError('RESOURCE_POOL_REQUIRED', 'Сначала настройте ресурсный пул')
            row = connection.execute(select(resource_quotas).where(condition)).mappings().first()
            if (row['revision'] if row else 0) != expected_revision:
                raise PlannerError('RESOURCE_REVISION_CONFLICT', 'Квота уже изменена')
            owner_column = resource_reservations.c.owner if scope == 'user' else resource_reservations.c.project_id
            usage = self.usage(connection, owner_column == subject)
            if any(usage[key] > value for key, value in values.items()):
                raise PlannerError('RESOURCE_CAPACITY_IN_USE', 'Нельзя уменьшить квоту ниже действующих reservations')
            payload = {'revision': expected_revision + 1, 'capacity': encoded(values)}
            connection.execute((update(resource_quotas).where(condition).values(**payload)) if row else
                               insert(resource_quotas).values(scope=scope, subject=subject, **payload))
        return {'scope': scope, 'subject': subject, 'revision': expected_revision + 1, 'capacity': values}

    def select_pool(self, connection, pool_id):
        rows = connection.execute(select(resource_pools).order_by(resource_pools.c.id)).mappings().all()
        if pool_id is None:
            if not rows:
                return None  # Compatibility for a database not yet configured for resource scheduling.
            if len(rows) != 1:
                raise PlannerError('RESOURCE_POOL_REQUIRED', 'Worker должен указать свой ресурсный пул')
            return self._pool(rows[0])
        for row in rows:
            if row['id'] == pool_id:
                return self._pool(row)
        raise PlannerError('RESOURCE_POOL_NOT_FOUND', 'Ресурсный пул не зарегистрирован')

    def worker_pool(self, connection, pool_id, executor):
        if executor not in WORKER_EXECUTORS:
            raise PlannerError('JOB_EXECUTOR_INVALID', 'Неизвестный executor worker')
        pool = self.select_pool(connection, pool_id)
        expected = executor if executor in CONTAINER_EXECUTORS else 'process'
        if pool and pool['executor'] != expected:
            raise PlannerError('RESOURCE_EXECUTOR_MISMATCH', 'Режим worker не соответствует настроенному пулу')
        return pool

    def admit(self, connection, job, kind, request):
        requested = {'cpu_count': request['cpu_count'], 'rss_bytes': request['rss_bytes'], 'max_jobs': 1}
        pools = [self._pool(row) for row in connection.execute(select(resource_pools)).mappings()]
        required = request.get('requirements', {}).get('executor')
        compatible = [pool for pool in pools if kind in pool['kinds'] and executor_matches(required, pool['executor'])]
        if required and not compatible and (pools or not executor_matches(required, 'process')):
            raise PlannerError('RESOURCE_EXECUTOR_UNAVAILABLE', 'Для запроса не настроен совместимый изолированный пул')
        if pools and not any(all(value <= pool['capacity'][key] for key, value in requested.items()) for pool in compatible):
            raise PlannerError('RESOURCE_REQUEST_EXCEEDS_POOLS', 'Запрос не помещается ни в один настроенный пул')
        for scope, subject in [('user', job['owner']), ('project', job['project_id'])]:
            policy = connection.execute(select(resource_quotas.c.capacity).where(
                resource_quotas.c.scope == scope, resource_quotas.c.subject == subject)).scalar_one_or_none()
            if policy is not None and any(value > json.loads(policy)[key] for key, value in requested.items()):
                raise PlannerError('RESOURCE_REQUEST_EXCEEDS_QUOTA', 'Запрос превышает квоту', scope=scope)

    def reason(self, connection, pool, job, *, executor='connected'):
        table = resource_reservations
        if connection.execute(select(table.c.job_id).where(table.c.job_id == job['id'], table.c.released_at.is_(None))).first():
            return {'code': '0929_PREVIOUS_EXECUTOR_NOT_STOPPED'}
        document = connection.execute(select(job_resource_requests.c.document).where(job_resource_requests.c.job_id == job['id'])).scalar_one_or_none()
        if document is None:
            return {'code': '1052_RESOURCE_REQUEST_NOT_INDEXED'} if pool or executor == 'docker' else None
        request = json.loads(document)
        required = request['requirements'].get('executor')
        if not executor_matches(required, executor) or (required and not executor_matches(
                required, pool['executor'] if pool else 'process')):
            return {'code': '1031_RESOURCE_EXECUTOR_UNAVAILABLE'}
        if pool is None:
            return None
        if not pool['enabled'] or job['execution_kind'] not in pool['kinds']:
            return {'code': '1043_RESOURCE_POOL_UNAVAILABLE'}
        if pool['environments'] is not None and request['engine_digest'] not in pool['environments']:
            return {'code': '1029_RESOURCE_ENVIRONMENT_UNAVAILABLE'}
        if request['requirements'].get('gpu_count', 0):
            return {'code': '0479_GPU_ADMISSION_UNAVAILABLE'}
        checks = [(pool['capacity'], self.usage(connection, table.c.pool_id == pool['id']), 'pool')]
        for scope, subject, column in [('user', job['owner'], table.c.owner), ('project', job['project_id'], table.c.project_id)]:
            quota = connection.execute(select(resource_quotas.c.capacity).where(
                resource_quotas.c.scope == scope, resource_quotas.c.subject == subject)).scalar_one_or_none()
            if quota is not None:
                checks.append((json.loads(quota), self.usage(connection, column == subject), scope))
        for limits, used, scope in checks:
            for key, amount in {'cpu_count': request['cpu_count'], 'rss_bytes': request['rss_bytes'], 'max_jobs': 1}.items():
                if amount > limits[key]:
                    return {'code': error_code('RESOURCE_REQUEST_EXCEEDS_LIMIT'), 'scope': scope, 'resource': key, 'requested': amount, 'limit': limits[key]}
                if amount + used[key] > limits[key]:
                    return {'code': error_code('RESOURCE_BUSY'), 'scope': scope, 'resource': key}
        return None

    @staticmethod
    def reserve(connection, pool, job, generation, stamp):
        document = connection.execute(select(job_resource_requests.c.document).where(job_resource_requests.c.job_id == job['id'])).scalar_one()
        request = json.loads(document)
        connection.execute(insert(resource_reservations).values(job_id=job['id'], generation=generation,
            pool_id=pool['id'], pool_revision=pool['revision'], owner=job['owner'], project_id=job['project_id'],
            cpu_count=request['cpu_count'], rss_bytes=request['rss_bytes'], created_at=stamp))
