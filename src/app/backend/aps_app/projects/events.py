"""Durable presentation events, separate from the scientific MSB journal.

Queue transactions write a small outbox without locking project rows. Delivery
takes the project lock only; it never waits for a job lock. This preserves the
project -> job lock order used by authorized commands and avoids publication
deadlocks. A rolled-back queue update cannot leak a notification.
"""

import json
import uuid

from sqlalchemy import delete, insert, select, update

from aps_app.db.schema import events, job_notifications, projects, submissions
from planner.storage.local_project_store import json_bytes


def append_event(connection, project_id, kind, branch_id=None, revision=None, *, run_id=None,
                 payload=None, entity_ref=None):
    query = select(projects.c.event_cursor).where(projects.c.id == project_id)
    if connection.dialect.name == 'postgresql':
        query = query.with_for_update()
    cursor = connection.execute(query).scalar_one() + 1
    connection.execute(update(projects).where(projects.c.id == project_id).values(event_cursor=cursor))
    connection.execute(insert(events).values(project_id=project_id, cursor=cursor, kind=kind,
        branch_id=branch_id, revision=revision, run_id=run_id, entity_ref=entity_ref,
        payload=json_bytes(payload or {}).decode()))
    return cursor


def notify_job(connection, job_id, version, status, requested):
    source = connection.execute(select(submissions).where(submissions.c.job_id == job_id)).mappings().first()
    if source is not None:
        connection.execute(insert(job_notifications).values(id=uuid.uuid4().hex, project_id=source['project_id'],
            job_id=job_id, version=version, branch_id=source['branch_id'], revision=source['revision'],
            status=status, requested=requested))


def deliver_job_events(connection, project_id, *, limit=200):
    # The caller holds the project row lock. Per-job versions preserve lifecycle
    # order even if the wall clock changes. Different jobs have no global clock.
    rows = connection.execute(select(job_notifications).where(job_notifications.c.project_id == project_id)
        .order_by(job_notifications.c.job_id, job_notifications.c.version).limit(limit)).mappings().all()
    for row in rows:
        append_event(connection, project_id, 'job.changed', row['branch_id'], row['revision'],
            run_id=row['job_id'], payload={'status': row['status'], 'requested': row['requested'], 'version': row['version']})
    if rows:
        connection.execute(delete(job_notifications).where(job_notifications.c.id.in_([row['id'] for row in rows])))


def public_event(row):
    return dict(row) | {'payload': json.loads(row['payload'])}
