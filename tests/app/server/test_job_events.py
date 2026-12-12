"""Queue commands, outbox recovery and bounded logs share both backend contracts."""

import base64

import pytest
from aps_app.db.schema import job_notifications, projects
from aps_app.jobs.job_manager import JobManager
from aps_app.jobs.queue.store import SQLQueueStore
from aps_app.projects.service import ProjectService
from sqlalchemy import func, select

from planner.domain import DataProduct, EngineProfile, PipelineDefinition
from planner.errors import PlannerError
from planner.storage.local_project_store import ProjectStore


@pytest.fixture
def managed(database, tmp_path):
    store = ProjectStore(tmp_path / 'data')
    jobs = JobManager(store, queue_store=SQLQueueStore(database))
    service = ProjectService(database, store, jobs=jobs, plugins=())
    created = service.create('owner')
    project, revision = created['project_id'], created['revision']
    service.fork(project, revision, 'work', 'owner')
    for entity in (DataProduct(name='input', format_id='fixture', data={'value': 7}),
            PipelineDefinition(name='graph', profile=EngineProfile(name='explicit'),
                               steps={'read': {'operation': 'inspect', 'obj': '@input', 'get': 'data'}})):
        revision = service.configure(project, 'work', 'owner', base_revision=revision, entity=entity.to_dict())['revision']
    arguments = {'revision': revision, 'operation': 'run_pipeline', 'object_name': 'graph',
                 'attributes': {'bindings': {'input': 'input'}}, 'request_key': 'initial'}
    job = service.submit(project, 'work', 'owner', **arguments)['job_id']
    return service, project, job, arguments


def test_command_receipts_and_versions_preserve_intent_after_later_changes(managed):
    service, project, job, _ = managed
    initial = service.read_job(project, job, 'owner')
    assert initial['version'] == 0 and initial['phase'] == 'QUEUED'
    paused = service.control_job(project, job, 'owner', action='pause', expected_version=0, request_key='pause')
    assert paused['status'] == 'PAUSED' and paused['version'] == 1
    service.control_job(project, job, 'owner', action='resume', expected_version=1, request_key='resume')
    replay = service.control_job(project, job, 'owner', action='pause', expected_version=0, request_key='pause')
    assert replay == paused | {'reused': True}
    assert service.read_job(project, job, 'owner')['status'] == 'QUEUED'
    with pytest.raises(PlannerError, match='JOB_VERSION_CONFLICT'):
        service.control_job(project, job, 'owner', action='cancel', expected_version=0, request_key='stale')
    with pytest.raises(PlannerError, match='IDEMPOTENCY_CONFLICT'):
        service.control_job(project, job, 'owner', action='cancel', expected_version=2, request_key='pause')
    stopped = service.control_job(project, job, 'owner', action='cancel', expected_version=2, request_key='cancel')
    assert stopped['status'] == 'CANCELLED' and stopped['version'] == 3


def test_running_control_is_distinct_and_progress_does_not_invalidate_control_version(managed):
    service, project, job, _ = managed
    claimed = service.jobs.claim(job_id=job)
    service.jobs.update(job, claimed['token'], progress={'private-measurement': [1, 2, 3]})
    assert service.read_job(project, job, 'owner')['version'] == 1
    state = service.control_job(project, job, 'owner', action='cancel', expected_version=1, request_key='cancel')
    assert state['status'] == 'RUNNING' and state['phase'] == 'CANCELLING'
    service.jobs.update(job, claimed['token'], status='CANCELLED')
    page = service.events(project, 'owner')
    changes = [item for item in page['events'] if item['run_id'] == job]
    assert [item['payload']['status'] for item in changes] == ['QUEUED', 'RUNNING', 'RUNNING', 'CANCELLED']
    assert [item['payload']['version'] for item in changes] == [0, 1, 2, 3]
    assert all('private-measurement' not in str(item) for item in changes)
    assert service.events(project, 'owner', after=page['cursor'])['events'] == []


def test_outbox_delivery_rollback_does_not_lose_or_duplicate_events(managed, monkeypatch):
    from aps_app.projects import events as event_module
    service, project, job, _ = managed
    claimed = service.jobs.claim(job_id=job)
    service.jobs.update(job, claimed['token'], status='FAILED', error='fixture failure')
    with service.database.transaction() as connection:
        cursor = connection.execute(select(projects.c.event_cursor).where(projects.c.id == project)).scalar_one()
    original = event_module.append_event
    def crash(*args, **kwargs):
        original(*args, **kwargs)
        raise OSError('lost delivery transaction')
    monkeypatch.setattr(event_module, 'append_event', crash)
    with pytest.raises(OSError, match='lost delivery'):
        service.events(project, 'owner')
    with service.database.transaction() as connection:
        assert connection.execute(select(func.count()).select_from(job_notifications)).scalar_one() == 2
        assert connection.execute(select(projects.c.event_cursor).where(projects.c.id == project)).scalar_one() == cursor
    monkeypatch.setattr(event_module, 'append_event', original)
    page = service.events(project, 'owner', after=cursor)
    assert [item['payload']['status'] for item in page['events']] == ['RUNNING', 'FAILED']
    assert len({item['cursor'] for item in page['events']}) == 2
    assert service.events(project, 'owner', after=page['cursor'])['events'] == []


def test_controls_logs_and_job_events_enforce_membership_and_ownership(managed):
    service, project, job, _ = managed
    service.set_member(project, 'owner', 'operator', role='operator')
    with pytest.raises(PlannerError, match='PROJECT_FORBIDDEN'):
        service.control_job(project, job, 'operator', action='cancel', expected_version=0, request_key='other')
    service.set_member(project, 'owner', 'limited', role='operator', read_paths=['/items/input'], write_paths=[])
    with pytest.raises(PlannerError, match='PROJECT_FORBIDDEN'):
        service.read_log(project, job, 'limited')
    limited = service.events(project, 'limited')
    assert not any(item['run_id'] for item in limited['events'])
    assert limited['cursor'] == limited['head_cursor']
    service.remove_member(project, 'owner', 'limited')
    with pytest.raises(PlannerError, match='PROJECT_NOT_FOUND'):
        service.events(project, 'limited', after=limited['cursor'])


def test_log_pages_are_bounded_exact_bytes_and_never_follow_symlinks(managed, tmp_path):
    service, project, job, _ = managed
    assert service.read_log(project, job, 'owner')['available'] is False
    path = service.store.project_path(project) / 'runs' / job / 'worker.log'
    content = 'Начало\nfinished\n'.encode()
    path.write_bytes(content)
    offset, output = 0, b''
    while offset < len(content):
        page = service.read_log(project, job, 'owner', offset=offset, limit=3)
        output += base64.b64decode(page['data_base64'])
        assert offset < page['next_offset'] <= offset + 3
        offset = page['next_offset']
    assert output == content
    with pytest.raises(PlannerError, match='PAGE_INVALID'):
        service.read_log(project, job, 'owner', limit=65537)
    with pytest.raises(PlannerError, match='LOG_CURSOR_INVALID'):
        service.read_log(project, job, 'owner', offset=len(content) + 1)
    private = tmp_path / 'private'
    private.write_bytes(b'not a job log')
    path.unlink()
    path.symlink_to(private)
    with pytest.raises(PlannerError, match='LOG_PATH_INVALID'):
        service.read_log(project, job, 'owner')


def test_unknown_external_outcome_is_delivered_but_cannot_resume(managed):
    service, project, job, _ = managed
    claimed = service.jobs.claim(job_id=job)
    service.jobs.queue.recover_stopped(job, claimed['token'], claimed['fencing_token'],
        executor_stopped=True, external_outcome_unknown=True)
    state = service.read_job(project, job, 'owner')
    assert state['status'] == 'UNKNOWN_EXTERNAL_OUTCOME'
    with pytest.raises(PlannerError, match='JOB_TRANSITION_INVALID'):
        service.control_job(project, job, 'owner', action='resume', expected_version=state['version'], request_key='unsafe')
    assert service.events(project, 'owner')['events'][-1]['payload']['status'] == 'UNKNOWN_EXTERNAL_OUTCOME'
