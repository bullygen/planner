"""The same queue conformance cases run on SQLite and a private PostgreSQL schema."""

import os
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

import pytest
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.schema import CreateSchema, DropSchema

from aps_app.db.database import Database
from aps_app.jobs.queue_store import SQLQueueStore
from planner.errors import PlannerError


@pytest.fixture
def queue(tmp_path):
    url = os.environ.get('APS_TEST_DATABASE_URL')
    schema = 'aps_test_' + uuid.uuid4().hex
    control = None
    if url:
        parsed = make_url(url)
        assert parsed.host in (None, '') and str(parsed.query.get('host', '')).startswith('/tmp/aps-postgres-'), \
            'Conformance uses only the explicitly prepared private local cluster'
        control = create_engine(parsed, hide_parameters=True)
        with control.begin() as connection:
            connection.execute(CreateSchema(schema))
        database = Database(parsed.update_query_dict({'options': '-csearch_path=' + schema}))
    else:
        database = Database.sqlite(tmp_path / 'queue.sqlite')
    clock = [time.time()]
    store = SQLQueueStore(database, clock=lambda: clock[0], lease_seconds=30.)
    try:
        yield store, clock
    finally:
        database.close()
        if control is not None:
            with control.begin() as connection:
                connection.execute(DropSchema(schema, cascade=True))
            control.dispose()


def submit(queue, *, project='project', kind='worker', number=0):
    identifier = uuid.uuid4().hex
    now = datetime.now(UTC).isoformat()
    queue.insert_job({'id': identifier, 'project_id': project, 'operation': 'run_pipeline',
        'object_name': 'workflow', 'attributes': '{"value":7}', 'owner': 'operator', 'status': 'QUEUED',
        'requested': None, 'token': None, 'progress': '{}', 'error': None, 'created_at': now,
        'updated_at': now, 'fingerprint': 'immutable-input', 'result_name': None, 'pid': None}, kind,
        {'sha256': 'a' * 64, 'idempotency_key': 'b' * 64})
    return identifier


def test_independent_submissions_keep_same_content_identity(queue):
    store, _ = queue
    first, second = submit(store), submit(store)
    assert first != second
    assert store.envelope_identity(first)['idempotency_key'] == store.envelope_identity(second)['idempotency_key']
    assert store.get(first)['attributes'] == {'value': 7}
    assert len(store.list(limit=1)) == 1 and len(store.list(limit=1, offset=1)) == 1


def test_claims_are_unique_across_concurrent_connections_and_pools(queue):
    store, _ = queue
    wanted = {submit(store) for _ in range(12)}
    trainer = submit(store, kind='trainer')
    def claim(_):
        result = store.claim()
        return result['id'] if result else None
    with ThreadPoolExecutor(max_workers=6) as pool:
        observed = list(pool.map(claim, range(18)))
    claimed = [item for item in observed if item is not None]
    assert len(claimed) == len(set(claimed)) == 12 and set(claimed) == wanted
    assert store.claim(kind='trainer')['id'] == trainer


def test_expiry_does_not_imply_executor_death_or_retry(queue):
    store, clock = queue
    identifier = submit(store)
    first = store.claim(job_id=identifier)
    clock[0] += 31
    assert store.claim(job_id=identifier) is None
    assert [item['id'] for item in store.expired()] == [identifier]
    with pytest.raises(PlannerError, match='JOB_LEASE_EXPIRED'):
        store.update(identifier, first['token'], {'progress': {'step': 2}})
    with pytest.raises(PlannerError, match='JOB_EXECUTOR_NOT_STOPPED'):
        store.recover_stopped(identifier, first['token'], first['fencing_token'], executor_stopped=False)
    assert store.get(identifier)['status'] == 'RUNNING'


def test_new_attempt_fences_every_old_update_and_publication(queue):
    store, clock = queue
    identifier = submit(store)
    first = store.claim(job_id=identifier)
    clock[0] += 31
    store.recover_stopped(identifier, first['token'], first['fencing_token'], executor_stopped=True)
    store.transition(identifier, 'PAUSED', 'QUEUED', None)
    second = store.claim(job_id=identifier)
    assert second['fencing_token'] == first['fencing_token'] + 1
    assert second['token'] != first['token']
    published = []
    with pytest.raises(PlannerError, match='JOB_CLAIM_LOST'), store.publication_guard(
            identifier, first['token'], generation=first['fencing_token']):
        published.append('stale')
    assert not published
    with pytest.raises(PlannerError, match='JOB_CLAIM_LOST'):
        store.update(identifier, first['token'], {'status': 'COMPLETE'})
    with store.publication_guard(identifier, second['token'], generation=second['fencing_token']):
        published.append('current')
    assert published == ['current']


def test_heartbeat_preserves_generation_and_extends_lease(queue):
    store, clock = queue
    identifier = submit(store)
    first = store.claim(job_id=identifier)
    clock[0] += 20
    store.update(identifier, first['token'], {'progress': {'step': 1}})
    clock[0] += 15
    current = store.check_claim(identifier, first['token'], generation=first['fencing_token'])
    assert current['fencing_token'] == first['fencing_token']
    assert current['lease_expires_at'] > first['lease_expires_at']
    assert not store.expired()


def test_row_lock_serializes_publication_and_revocation(queue):
    store, _ = queue
    identifier = submit(store)
    first = store.claim(job_id=identifier)
    entering, changed = threading.Event(), threading.Event()
    order = []
    def revoke():
        entering.set()
        store.recover_stopped(identifier, first['token'], first['fencing_token'], executor_stopped=True)
        order.append('revoked')
        changed.set()
    with ThreadPoolExecutor(max_workers=1) as pool:
        with store.publication_guard(identifier, first['token'], generation=first['fencing_token']):
            task = pool.submit(revoke)
            assert entering.wait(2)
            assert not changed.wait(.1)
            order.append('published')
        task.result(timeout=5)
    assert order == ['published', 'revoked']


def test_unknown_external_outcome_is_explicit_and_not_claimable(queue):
    store, clock = queue
    identifier = submit(store)
    first = store.claim(job_id=identifier)
    clock[0] += 31
    store.recover_stopped(identifier, first['token'], first['fencing_token'], executor_stopped=True,
                          external_outcome_unknown=True)
    assert store.get(identifier)['status'] == 'UNKNOWN_EXTERNAL_OUTCOME'
    assert store.claim(job_id=identifier) is None


def test_publication_reconciliation_can_acknowledge_expired_own_claim_only(queue):
    store, clock = queue
    identifier = submit(store)
    first = store.claim(job_id=identifier)
    clock[0] += 31
    with pytest.raises(PlannerError, match='JOB_LEASE_EXPIRED'), store.publication_guard(identifier, first['token']):
        pytest.fail('An expired executor cannot publish')
    store.update(identifier, first['token'], {'status': 'COMPLETE'}, allow_expired=True)
    assert store.get(identifier)['status'] == 'COMPLETE'
    with pytest.raises(PlannerError, match='JOB_CLAIM_LOST'):
        store.update(identifier, 'different-token', {'status': 'COMPLETE'}, allow_expired=True)


def test_job_manager_and_separate_worker_share_selected_backend(queue, tmp_path, monkeypatch):
    from aps_app.jobs.job_manager import JobManager
    from aps_app.jobs.worker import run_worker
    from planner.domain import DataProduct, EngineProfile, PipelineDefinition
    from planner.storage.local_project_store import ProjectStore
    backend, _ = queue
    monkeypatch.setenv('APS_DATABASE_URL', backend.database.engine.url.render_as_string(hide_password=False))
    store = ProjectStore(tmp_path / 'projects')
    project = store.create('bounded')
    project.add_item(DataProduct(name='input', format_id='fixture', data={'value': 7}))
    workflow = PipelineDefinition(name='graph', profile=EngineProfile(name='explicit'), steps={
        'read': {'operation': 'inspect', 'obj': '@input', 'get': 'data'}})
    project.add_item(workflow)
    store.save(project.name, project)
    manager = JobManager(store)
    submitted = manager.enqueue(project.name, 'run_pipeline', workflow.name, {'bindings': {'input': 'input'}},
                                'operator', project.fingerprint())
    run_worker(store.root, once=True, job_id=submitted['id'])
    final = manager.get(submitted['id'])
    assert final['status'] == 'COMPLETE', final
    result = store.open(project.name).get_item(final['result_name'])
    assert result.data['steps']['read']['output']['value'] == {'value': 7}
    manifest = store.open(project.name).get_item(submitted['id'])
    assert manifest.provenance['fencing_token'] == 1
    assert manifest.provenance['executor']['packages']['sqlalchemy'] == '2.0.58'
