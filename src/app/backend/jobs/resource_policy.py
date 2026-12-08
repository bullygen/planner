"""Настраиваемые GUI бюджеты worker/trainer; физические пределы не подменяются."""

import json
import os
from pathlib import Path

import psutil

from aps_app.jobs.compute_budget import DEFAULT_LIMITS, default_limits, validate_limits
from planner.errors import PlannerError
from planner.storage.local_project_store import digest


def resource_ceilings():
    """Deploy передаёт пределы обеих ролей: web container может иметь иную RAM."""
    configured = os.environ.get("MISSION_PLANNER_RESOURCE_CAPS")
    if configured is not None:
        try:
            caps = json.loads(configured)
        except ValueError:
            raise PlannerError("RESOURCE_CAPS_INVALID", "MISSION_PLANNER_RESOURCE_CAPS должен содержать JSON object пределов служб") from None
    else:
        memory = psutil.virtual_memory().total
        cpus = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count() or 1
        # Без deploy metadata учитывать видимую cgroup текущего процесса.
        try:
            record = next(line for line in Path('/proc/self/cgroup').read_text().splitlines() if line.startswith('0::'))
            group = Path('/sys/fs/cgroup') / record[3:].lstrip('/')
            while group.is_relative_to('/sys/fs/cgroup'):
                try:
                    limit = (group / 'memory.max').read_text().strip()
                    if limit != 'max': memory = min(memory, int(limit))
                except (OSError, ValueError):
                    pass
                try:
                    quota, period = (group / 'cpu.max').read_text().split()
                    if quota != 'max': cpus = min(cpus, max(1, int(quota) // int(period)))
                except (OSError, ValueError, ZeroDivisionError):
                    pass
                group = group.parent
        except (OSError, StopIteration, ValueError):
            pass
        caps = {kind: {"rss_bytes": memory, "cpu_count": cpus} for kind in ("worker", "trainer")}
    if not isinstance(caps, dict) or set(caps) != {"worker", "trainer"}:
        raise PlannerError("RESOURCE_CAPS_INVALID", "Нужны пределы worker/trainer")
    for value in caps.values():
        if not isinstance(value, dict) or set(value) != {"rss_bytes", "cpu_count"}:
            raise PlannerError("RESOURCE_CAPS_INVALID", "Пределы роли содержат RAM и CPU")
        try:
            validate_limits(value)
        except PlannerError:
            raise PlannerError("RESOURCE_CAPS_INVALID", "RAM и CPU службы должны быть положительными целыми числами") from None
    return caps


def _database(data_root):
    from sqlalchemy import inspect
    from aps_app.db.database import Database
    database = Database.for_root(data_root, migrate=False)
    if not inspect(database.engine).has_table('installation_settings'):
        database.migrate()
    return database


def _status(data_root, encoded):
    path = Path(data_root) / 'system' / 'resource-policy.json'
    caps = resource_ceilings()
    if encoded is not None or path.is_file():
        try:
            record = json.loads(encoded if encoded is not None else path.read_text())
        except (OSError, ValueError):
            raise PlannerError("COMPUTE_BUDGET_INVALID", "Не удалось прочитать сохранённую политику ресурсов") from None
        policies = record.get('policies') if isinstance(record, dict) else None
    else:
        policies = {kind: default_limits() for kind in caps}
        for kind, values in policies.items():
            for key, limit in caps[kind].items(): values[key] = min(values[key], limit)
        record = {"policies": policies}
    if not isinstance(policies, dict) or set(policies) != set(caps):
        raise PlannerError("COMPUTE_BUDGET_INVALID", "Сохранённая политика должна содержать worker и trainer")
    for values in policies.values():
        validate_limits(values)
        if set(values) != set(DEFAULT_LIMITS):
            raise PlannerError("COMPUTE_BUDGET_INVALID", "Сохранённая политика должна содержать все поля бюджета")
    over_capacity = {kind: {key: {'requested': values[key], 'limit': limit}
                            for key, limit in caps[kind].items() if values[key] > limit}
                     for kind, values in policies.items()}
    return {"policies": policies, "ceilings": caps, "revision": digest(record),
            "over_capacity": over_capacity,
            "enforcement": {"rss_bytes": "sampled_process_tree; container_ceiling_is_hard",
                            "cpu_count": "process_affinity_and_library_threads",
                            "applies_to": "new_jobs; existing_job_snapshot_is_preserved"}}


def policy_status(data_root):
    from contextlib import closing
    from sqlalchemy import select
    from aps_app.db.schema import installation_settings as settings
    with closing(_database(data_root)) as database, database.transaction() as connection:
        encoded = connection.scalar(select(settings.c.value).where(settings.c.name == 'resource-policy'))
    return _status(data_root, encoded)


def update_policy(data_root, policies, revision):
    """Apply the expected revision and both role limits in one database transaction."""
    from contextlib import closing
    from sqlalchemy import select, update
    from aps_app.db.schema import installation_settings as settings
    with closing(_database(data_root)) as database, database.transaction(write=True) as connection:
        row = settings.c.name == 'resource-policy'
        current = _status(data_root, connection.scalar(select(settings.c.value).where(row).with_for_update()))
        if revision != current['revision']:
            raise PlannerError("REVISION_CONFLICT", "Настройки ресурсов уже изменены; обновите форму")
        if not isinstance(policies, dict) or set(policies) != {"worker", "trainer"}:
            raise PlannerError("COMPUTE_BUDGET_INVALID", "Укажите настройки worker и trainer")
        for kind, values in policies.items():
            validate_limits(values)
            if set(values) != set(DEFAULT_LIMITS):
                raise PlannerError("COMPUTE_BUDGET_INVALID", "Укажите все поля бюджета роли")
            if any(values[key] > limit for key, limit in current['ceilings'][kind].items()):
                raise PlannerError("RESOURCE_CAPACITY_EXCEEDED", "Запрос превышает доступные серверные RAM/CPU", role=kind)
        encoded = json.dumps({'policies': policies})
        connection.execute(update(settings).where(row).values(value=encoded))
        return _status(data_root, encoded)
