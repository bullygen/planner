"""Durable receipts for all mutating commands. Domain transactions retain their own CAS and keys."""

import json
import time
from uuid import uuid4

from aps_app.db.schema import mcp_connections
from aps_app.db.schema import mcp_requests as requests
from sqlalchemy import insert, select, update
from sqlalchemy.exc import IntegrityError

from planner.domain.content import digest, json_bytes
from planner.errors import PlannerError


def activity(state, who, **fields):
    now = state.auth.clock()
    with state.auth.database.transaction(write=True) as db:
        db.execute(update(mcp_connections).where(mcp_connections.c.id == who['credential_id']).values(last_used=now, **fields))


def receipt(c, key, job_id):
    if job_id is not None:
        return c.projects.command_receipt(c.pid, job_id, c.user, key)
    with c.projects.database.transaction() as conn:
        saved = conn.scalar(select(requests.c.response).where(requests.c.id == digest([c.user, c.pid, key]),
                                                           requests.c.expires.is_(None)))
    run = json.loads(saved).get('data', {}).get('run_id') if saved else None
    if not run:
        return c.projects.submission_receipt(c.pid, c.user, key)
    # Workspace submissions have their own internal key. Never replay data from a former grant here.
    state = c.projects.read_job(c.pid, run, c.user)
    from .references import ref
    return dict(job_id=run, branch_id=state['branch_id'], revision=state['revision'], run_ref=ref(c.pid, 'job', run))


def execute_once(c, action, args):
    db = c.projects.database
    key = digest([c.user, c.pid, c.request_id])
    fingerprint = digest([c.op, c.kind, c.key, c.bound, args])
    owner = uuid4().hex
    start = time.monotonic()
    # Do not keep a service DB lock while Git or the worker queue takes its own transaction.
    while True:
        now = time.time()
        try:
            with db.transaction(write=True) as conn:
                row = conn.execute(select(requests).where(requests.c.id == key).with_for_update()).mappings().first()
                if row is None:
                    conn.execute(insert(requests).values(id=key, request_hash=fingerprint, response=owner, expires=now + 120))
                    break
                if row['request_hash'] != fingerprint:
                    raise PlannerError('IDEMPOTENCY_CONFLICT', 'Этот request_id уже использован для другого запроса')
                if row['expires'] is None:
                    receipt = json.loads(row['response'])
                    if receipt['access'] != digest(c.policy):
                        raise PlannerError('TOKEN_SCOPE', 'Права изменились. Перечитайте состояние объекта.')
                    if 'error' in receipt:
                        error = receipt['error']
                        raise PlannerError(error['code'], error['message'], **error['details'])
                    return receipt['data']
                if row['expires'] < now:
                    conn.execute(update(requests).where(requests.c.id == key).values(response=owner, expires=now + 120))
                    break
        except IntegrityError:
            continue
        if time.monotonic() - start > 10:
            raise PlannerError('MCP_REQUEST_PENDING', 'Повторите вызов с тем же request_id')
        time.sleep(.04)
    receipt = {'access': digest(c.policy)}
    try:
        receipt['data'] = action(args)
    except PlannerError as exc:
        receipt['error'] = exc.to_dict()
        raise
    finally:
        if len(receipt) > 1:
            with db.transaction(write=True) as conn:
                conn.execute(update(requests).where(requests.c.id == key, requests.c.response == owner).values(
                    response=json_bytes(receipt).decode(), expires=None))
    return receipt['data']
