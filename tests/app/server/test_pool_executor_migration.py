"""Executor migration preserves prior pool policies and cannot retype live reservations."""

import pytest

from planner.errors import PlannerError

from .test_resource_leases import pool, queue, stop, submit

__all__ = ['queue']


def test_live_pool_cannot_be_retyped_and_process_worker_cannot_borrow_podman_pool(queue):
    queue, _ = queue
    pool(queue)
    identifier, _ = submit(queue)
    claim = queue.claim(job_id=identifier)
    with pytest.raises(PlannerError, match='RESOURCE_CAPACITY_IN_USE'):
        pool(queue, expected_revision=1, executor='podman')
    stop(queue, claim)
    assert pool(queue, expected_revision=1, executor='podman')['executor'] == 'podman'
    with pytest.raises(PlannerError, match='RESOURCE_EXECUTOR_MISMATCH'):
        queue.claim()


@pytest.mark.parametrize('required,other', [('docker', 'podman'), ('podman', 'docker')])
def test_docker_and_podman_claim_only_their_own_pinned_requests(queue, required, other):
    queue, _ = queue
    pool(queue)
    pool(queue, name=other, executor=other)
    with pytest.raises(PlannerError, match='RESOURCE_EXECUTOR_UNAVAILABLE'):
        submit(queue, executor=required)
    pool(queue, name=required, executor=required)
    identifier, _ = submit(queue, executor=required)
    assert queue.claim(job_id=identifier, pool_id='host') is None
    assert queue.claim(job_id=identifier, pool_id=other, executor=other) is None
    assert queue.claim(job_id=identifier, pool_id=required, executor=required)['id'] == identifier


def test_process_capacity_cannot_make_an_impossible_container_request_admissible(queue):
    queue, _ = queue
    pool(queue, name='local', ram=400)
    pool(queue, name='containers', ram=50, executor='podman')
    with queue.database.transaction() as connection, pytest.raises(PlannerError, match='RESOURCE_REQUEST_EXCEEDS_POOLS'):
        queue.resources.admit(connection, {'owner': 'user', 'project_id': 'project'}, 'worker',
            {'cpu_count': 1, 'rss_bytes': 100, 'requirements': {'executor': 'podman'}})
