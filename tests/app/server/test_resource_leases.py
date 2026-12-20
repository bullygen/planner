"""Transactional capacity and stop-before-release on SQLite and PostgreSQL."""

import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

import pytest
from aps_app.jobs.queue.store import SQLQueueStore

from planner.errors import PlannerError, error_code
from planner.runtime.compute_budget import DEFAULT_LIMITS
from planner.storage.local_project_store import digest, json_bytes


@pytest.fixture
def queue(database):
    clock = [time.time()]
    queue = SQLQueueStore(database, clock=lambda: clock[0])
    return queue, clock


def pool(queue, name='host', *, cpu=4, ram=400, count=4, **options):
    return queue.resources.configure_pool(name, capacity={'cpu_count': cpu, 'rss_bytes': ram, 'max_jobs': count}, **options)


def submit(queue, *, cpu=2, ram=100, owner='user', project='project', kind='worker', indexed=True, executor=None):
    identifier, stamp = uuid.uuid4().hex, datetime.now(UTC).isoformat()
    attributes = {'compute_budget': DEFAULT_LIMITS | {'cpu_count': cpu, 'rss_bytes': ram}}
    request = {'job_id': identifier, 'project_id': project, 'owner': owner, 'attributes': attributes,
               'engine_digest': 'a' * 64, 'execution_requirements': {'executor': executor} if executor else {}}
    record = {'id': identifier, 'project_id': project, 'owner': owner, 'operation': 'run_pipeline', 'object_name': 'graph',
        'attributes': json_bytes(attributes).decode(), 'status': 'QUEUED', 'requested': None, 'token': None,
        'progress': '{}', 'error': None, 'created_at': stamp, 'updated_at': stamp,
        'fingerprint': 'fixture', 'result_name': None, 'pid': None}
    queue.insert_job(record, kind, {'sha256': digest(request), 'idempotency_key': 'b' * 64},
                     resource_request=request if indexed else None)
    return identifier, request


def stop(queue, job):
    return queue.release_resources(job['id'], job['token'], job['fencing_token'], executor_stopped=True,
                                   receipt={'reason': 'fixture_executor_confirmed_stopped'})


def test_concurrent_worker_and_trainer_claims_share_capacity(queue):
    queue, _ = queue
    pool(queue, ram=250)
    for kind in ('worker', 'trainer'):
        for _ in range(4):
            submit(queue, kind=kind)
    def claim(kind):
        return queue.claim(kind=kind)
    with ThreadPoolExecutor(max_workers=4) as workers:
        results = list(workers.map(claim, ['worker', 'trainer'] * 6))
    claimed = [job for job in results if job]
    assert len(claimed) == 2 and len({job['id'] for job in claimed}) == 2
    assert queue.resources.snapshot()['pools'][0]['reserved'] == {'cpu_count': 4, 'rss_bytes': 200, 'max_jobs': 2}
    waits = [job['resource_wait'] for job in queue.list() if job['status'] == 'WAITING_RESOURCE']
    assert waits and all(reason['scope'] == 'pool' and reason['code'] == error_code('RESOURCE_BUSY')
                         and reason['resource'] in ('cpu_count', 'rss_bytes') for reason in waits)


def test_expiry_and_complete_do_not_free_capacity(queue):
    queue, clock = queue
    pool(queue, count=1)
    first, _ = submit(queue)
    second, _ = submit(queue)
    claim = queue.claim(job_id=first)
    clock[0] += 31
    assert queue.claim(job_id=second) is None
    queue.update(first, claim['token'], {'status': 'COMPLETE'}, allow_expired=True)
    assert queue.claim(job_id=second) is None
    with pytest.raises(PlannerError, match='JOB_EXECUTOR_NOT_STOPPED'):
        queue.release_resources(first, claim['token'], claim['fencing_token'], executor_stopped=False, receipt={'reason': 'expired'})
    assert stop(queue, claim)
    assert not stop(queue, claim)
    assert queue.claim(job_id=second)['id'] == second


def test_pause_resume_waits_for_previous_process_and_fences_late_release(queue):
    queue, _ = queue
    pool(queue)
    identifier, _ = submit(queue)
    first = queue.claim(job_id=identifier)
    queue.update(identifier, first['token'], {'status': 'PAUSED'})
    queue.transition(identifier, 'PAUSED', 'QUEUED', None)
    assert queue.claim(job_id=identifier) is None
    assert queue.get(identifier)['resource_wait']['code'] == '0929_PREVIOUS_EXECUTOR_NOT_STOPPED'
    stop(queue, first)
    second = queue.claim(job_id=identifier)
    assert second['fencing_token'] == first['fencing_token'] + 1
    with pytest.raises(PlannerError, match='JOB_CLAIM_LOST'):
        stop(queue, first)
    assert queue.resources.snapshot()['pools'][0]['reserved']['max_jobs'] == 1


def test_user_and_project_quotas_span_pools_and_revisions(queue):
    queue, _ = queue
    pool(queue, 'one'); pool(queue, 'two')
    limit = {'cpu_count': 4, 'rss_bytes': 400, 'max_jobs': 1}
    queue.resources.configure_quota('user', 'user', capacity=limit)
    queue.resources.configure_quota('project', 'project', capacity=limit)
    first, _ = submit(queue)
    claim = queue.claim(job_id=first, pool_id='one')
    second, _ = submit(queue, project='different')
    assert queue.claim(job_id=second, pool_id='two') is None
    assert queue.get(second)['resource_wait'] == {'code': error_code('RESOURCE_BUSY'), 'scope': 'user', 'resource': 'max_jobs'}
    third, _ = submit(queue, owner='different')
    assert queue.claim(job_id=third, pool_id='two') is None
    assert queue.get(third)['resource_wait'] == {'code': error_code('RESOURCE_BUSY'), 'scope': 'project', 'resource': 'max_jobs'}
    with pytest.raises(PlannerError, match='RESOURCE_REVISION_CONFLICT'):
        queue.resources.configure_quota('user', 'user', capacity=limit)
    with pytest.raises(PlannerError, match='RESOURCE_CAPACITY_IN_USE'):
        pool(queue, 'one', cpu=1, expected_revision=1)
    queue.resources.configure_quota('user', 'user', capacity=limit | {'max_jobs': 2}, expected_revision=1)
    assert queue.claim(job_id=second, pool_id='two')
    stop(queue, claim)
    assert queue.claim(job_id=third, pool_id='one')


def test_disabled_and_environment_unavailable_are_not_bypassed(queue):
    queue, _ = queue
    pool(queue, enabled=False)
    identifier, _ = submit(queue)
    assert queue.claim(job_id=identifier) is None
    assert queue.get(identifier)['resource_wait']['code'] == '1043_RESOURCE_POOL_UNAVAILABLE'
    queue.transition(identifier, 'WAITING_RESOURCE', 'PAUSED', 'pause')
    assert queue.get(identifier)['resource_wait'] is None
    queue.transition(identifier, 'PAUSED', 'QUEUED', None)
    pool(queue, expected_revision=1, environments=['c' * 64])
    assert queue.claim(job_id=identifier) is None
    assert queue.get(identifier)['resource_wait']['code'] == '1029_RESOURCE_ENVIRONMENT_UNAVAILABLE'
    pool(queue, expected_revision=2, environments=['a' * 64])
    assert queue.claim(job_id=identifier)


def test_oversized_request_is_rejected_without_queue_row(queue):
    queue, _ = queue
    pool(queue, cpu=1)
    with pytest.raises(PlannerError, match='RESOURCE_REQUEST_EXCEEDS_POOLS'):
        submit(queue, cpu=2)
    assert not queue.list()
    queue.resources.configure_quota('user', 'user', capacity={'cpu_count': 1, 'rss_bytes': 50, 'max_jobs': 1})
    with pytest.raises(PlannerError, match='RESOURCE_REQUEST_EXCEEDS_QUOTA'):
        submit(queue, cpu=1, ram=100)
    assert not queue.list()


@pytest.mark.parametrize('scope', ['pool', 'user', 'project'])
def test_limit_lowered_after_submission(queue, scope):
    queue, _ = queue
    pool(queue)
    identifier, _ = submit(queue)
    if scope == 'pool':
        pool(queue, cpu=1, expected_revision=1)
    else:
        queue.resources.configure_quota(scope, scope, capacity={'cpu_count': 1, 'rss_bytes': 400, 'max_jobs': 1})
    assert queue.claim(job_id=identifier) is None
    assert queue.get(identifier)['resource_wait'] == {
        'code': error_code('RESOURCE_REQUEST_EXCEEDS_LIMIT'), 'scope': scope,
        'resource': 'cpu_count', 'requested': 2, 'limit': 1}


def test_unindexed_request_requires_verified_backfill(queue):
    queue, _ = queue
    pool(queue)
    identifier, request = submit(queue, indexed=False)
    assert queue.claim(job_id=identifier) is None
    assert queue.get(identifier)['resource_wait']['code'] == '1052_RESOURCE_REQUEST_NOT_INDEXED'
    with pytest.raises(PlannerError, match='RESOURCE_REQUEST_CHANGED'):
        queue.record_resource_request(identifier, request | {'owner': 'other'})
    queue.record_resource_request(identifier, request)
    assert queue.claim(job_id=identifier)


def test_pool_activation_requires_stop_proof_for_legacy_complete_attempt(queue):
    queue, _ = queue
    identifier, _ = submit(queue)
    claim = queue.claim(job_id=identifier)
    queue.update(identifier, claim['token'], {'status': 'COMPLETE'})
    with pytest.raises(PlannerError, match='RESOURCE_MIGRATION_REQUIRED'):
        pool(queue)
    stop(queue, claim)
    assert pool(queue)['revision'] == 1


def test_configured_pools_require_selection_and_quotas_require_pool(queue):
    queue, _ = queue
    with pytest.raises(PlannerError, match='RESOURCE_POOL_REQUIRED'):
        queue.resources.configure_quota('user', 'user', capacity={'cpu_count': 1, 'rss_bytes': 1, 'max_jobs': 1})
    pool(queue, 'one'); pool(queue, 'two')
    submit(queue)
    with pytest.raises(PlannerError, match='RESOURCE_POOL_REQUIRED'):
        queue.claim()
    with pytest.raises(PlannerError, match='RESOURCE_POOL_NOT_FOUND'):
        queue.claim(pool_id='missing')
