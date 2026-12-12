"""Identical revision/ACL/concurrency contracts on SQLite and PostgreSQL."""

import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from aps_app.db.schema import revisions
from aps_app.projects.access import policy, project_view
from aps_app.projects.service import ProjectService
from sqlalchemy import select

from planner import MissionPlanner
from planner.domain import ArtifactRef, MissionProject
from planner.errors import PlannerError
from planner.storage.local_project_store import ProjectStore


@pytest.fixture
def service(database, tmp_path):
    return ProjectService(database, ProjectStore(tmp_path / 'data'), plugins=())


def entity(name='input', value=7):
    return {'type': 'DataProduct', 'name': name, 'format_id': 'test-input', 'data': {'value': value}}


def workspace(service):
    created = service.create('owner')
    project, revision = created['project_id'], created['revision']
    service.fork(project, revision, 'work', 'owner')
    return project, revision


def test_protected_original_and_fork_share_snapshot_without_reading_artifacts(service, monkeypatch):
    project, revision = workspace(service)
    def forbidden(*args, **kwargs):
        pytest.fail('Fork must not read or copy scientific artifacts')
    monkeypatch.setattr(service.store, 'read_artifact', forbidden)
    service.fork(project, revision, 'copy', 'owner')
    answer = service.configure(project, 'main', 'owner', base_revision=revision, entity=entity())
    assert answer['code'] == '0167_BRANCH_PROTECTED'
    assert service.read_draft(project, answer['draft_id'], 'owner')['status'] == 'rejected'


def test_revision_configure_uses_msb_journal_and_replay_without_mutating_original(service):
    project, revision = workspace(service)
    before = service.read(project, 'main', 'owner')['project']
    result = service.configure(project, 'work', 'owner', base_revision=revision, entity=entity())
    assert result['status'] == 'accepted', result
    view = service.read(project, 'work', 'owner')
    assert view['project']['items']['input']['data'] == {'value': 7}
    assert service.read(project, 'main', 'owner')['project'] == before
    assert service.store.open(project).to_dict() == before
    with service.database.transaction() as connection:
        record = connection.execute(select(revisions).where(revisions.c.id == result['revision'])).mappings().one()
    journal = json.loads(service.store.read_artifact(project, ArtifactRef.from_dict(json.loads(record['journal_ref']))))
    fresh = MissionProject.from_dict(before)
    with_planner = MissionPlanner(fresh, plugins=())
    try:
        assert not with_planner.replay(journal).failed
        assert fresh.to_dict() == view['project']
    finally:
        with_planner.close()


def test_concurrent_edits_keep_loser_text_and_explicit_conflict(service):
    project, revision = workspace(service)
    def change(number):
        return service.configure(project, 'work', 'owner', base_revision=revision,
            entity=entity('input' + str(number)), source_text='# my handwritten draft ' + str(number))
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(change, range(2)))
    assert sorted(row['status'] for row in results) == ['accepted', 'conflict']
    for number, row in enumerate(results):
        draft = service.read_draft(project, row['draft_id'], 'owner')
        assert draft['payload']['source_text'] == '# my handwritten draft ' + str(number)
    conflict = next(row for row in results if row['status'] == 'conflict')
    assert conflict['base_revision'] == revision and conflict['current_revision'] != revision
    assert len([row for row in service.events(project, 'owner')['events'] if row['kind'] == 'revision.changed']) == 1


def test_invalid_configuration_preserves_last_revision_and_draft(service):
    project, revision = workspace(service)
    result = service.configure(project, 'work', 'owner', base_revision=revision,
        entity={'type': 'UnknownPythonClass', 'name': 'bad'}, source_text='unfinished(')
    assert result['status'] == 'invalid'
    assert service.read(project, 'work', 'owner')['revision'] == revision
    assert service.read_draft(project, result['draft_id'], 'owner')['payload']['source_text'] == 'unfinished('


def test_creation_crash_keeps_acl_reservation_and_hides_partial_project(service, monkeypatch):
    from aps_app.db.schema import projects
    def fail(*args, **kwargs):
        raise OSError('injected write failure')
    monkeypatch.setattr(service, '_publish', fail)
    with pytest.raises(OSError, match='injected'):
        service.create('owner')
    assert service.list('owner') == []
    with service.database.transaction() as connection:
        row = connection.execute(select(projects)).mappings().one()
    assert row['ready'] == 0 and service.is_managed(row['id'])
    with pytest.raises(PlannerError, match='PROJECT_NOT_FOUND'):
        service.read(row['id'], 'main', 'owner')


def test_scope_projection_and_rights_are_independent_and_revocable(service):
    project, revision = workspace(service)
    first = service.configure(project, 'work', 'owner', base_revision=revision, entity=entity('public'))
    second = service.configure(project, 'work', 'owner', base_revision=first['revision'], entity=entity('secret', 'classified'))
    service.set_member(project, 'owner', 'specialist', role='editor',
        read_paths=['/items/public'], write_paths=['/items/public'])
    service.set_member(project, 'owner', 'operator', role='operator')
    service.set_member(project, 'owner', 'reader', role='reader')
    for actor in ('reader', 'operator'):
        with pytest.raises(PlannerError, match='PROJECT_FORBIDDEN'):
            service.configure(project, 'work', actor, base_revision=second['revision'], entity=entity('new'))
    view = service.read(project, 'work', 'specialist')
    assert set(view['project']['items']) == {'public'}
    assert 'classified' not in json.dumps(view) and 'secret' not in json.dumps(view)
    assert 'run' not in view['access']['capabilities']
    service.fork(project, second['revision'], 'specialist', 'specialist')
    with pytest.raises(PlannerError, match='PROJECT_FORBIDDEN'):
        service.configure(project, 'specialist', 'specialist', base_revision=second['revision'], entity=entity('secret'))
    with pytest.raises(PlannerError, match='PROJECT_NOT_FOUND'):
        service.read(project, 'work', 'infrastructure-admin')
    assert service.list('infrastructure-admin') == []
    service.remove_member(project, 'owner', 'specialist')
    for call in (lambda: service.read(project, 'specialist', 'specialist'),
                 lambda: service.events(project, 'specialist')):
        with pytest.raises(PlannerError, match='PROJECT_NOT_FOUND'):
            call()


def test_drafts_are_private_even_to_project_owner(service):
    project, revision = workspace(service)
    service.set_member(project, 'owner', 'editor', role='editor')
    service.fork(project, revision, 'editor', 'editor')
    result = service.configure(project, 'editor', 'editor', base_revision=revision, entity=entity())
    with pytest.raises(PlannerError, match='DRAFT_NOT_FOUND'):
        service.read_draft(project, result['draft_id'], 'owner')


def test_event_cursor_resumes_without_large_payload_or_hidden_data(service):
    project, revision = workspace(service)
    service.configure(project, 'work', 'owner', base_revision=revision, entity=entity('private', 'classified'))
    first = service.events(project, 'owner', limit=1)
    rest = service.events(project, 'owner', after=first['cursor'])
    assert rest['cursor'] == rest['head_cursor']
    assert all(item['cursor'] > first['cursor'] for item in rest['events'])
    assert 'classified' not in json.dumps(rest) and 'private' not in json.dumps(rest)
    assert service.events(project, 'owner', after=rest['cursor'])['events'] == []


def test_pointer_segment_boundaries_escaping_and_arrays_are_not_leaked():
    document = {'items': {'x': {'open': 1, 'closed': 2}, 'xy': {'secret': 3}, 'a/b': {'~': 4}},
                'list': [{'secret': 5}, {'open': 6}]}
    assert project_view(document, ['/items/x/open']) == {'items': {'x': {'open': 1}}}
    assert project_view(document, ['/items/a~1b/~0']) == {'items': {'a/b': {'~': 4}}}
    assert project_view(document, ['/list/1/open']) == {}
    with pytest.raises(PlannerError, match='ACCESS_POLICY_INVALID'):
        policy('editor', ['/items/x'], ['/items/xy'])


def test_revision_job_network_idempotency_and_separate_worker(service, monkeypatch):
    from aps_app.jobs.job_manager import JobManager
    from aps_app.jobs.queue.store import SQLQueueStore
    from aps_app.jobs.worker import run_worker

    from planner.domain import EngineProfile, PipelineDefinition

    database = service.database
    monkeypatch.setenv('APS_DATABASE_URL', database.engine.url.render_as_string(hide_password=False))
    service.jobs = JobManager(service.store, queue_store=SQLQueueStore(database))
    project, revision = workspace(service)
    configured = service.configure(project, 'work', 'owner', base_revision=revision, entity=entity())
    graph = PipelineDefinition(name='graph', profile=EngineProfile(name='explicit'), steps={
        'read': {'operation': 'inspect', 'obj': '@input', 'get': 'data'}})
    configured = service.configure(project, 'work', 'owner', base_revision=configured['revision'], entity=graph.to_dict())
    source_revision = configured['revision']
    kwargs = {'revision': source_revision, 'operation': 'run_pipeline', 'object_name': 'graph',
              'attributes': {'bindings': {'input': 'input'}}}
    def submit(_):
        return service.submit(project, 'work', 'owner', **kwargs, request_key='network-retry')
    with ThreadPoolExecutor(max_workers=2) as pool:
        answers = list(pool.map(submit, range(2)))
    assert answers[0]['job_id'] == answers[1]['job_id']
    assert sorted(answer['reused'] for answer in answers) == [False, True]
    job_id = answers[0]['job_id']
    independent = service.submit(project, 'work', 'owner', **kwargs, request_key='intentional-new-run')
    assert independent['job_id'] != job_id
    with pytest.raises(PlannerError, match='IDEMPOTENCY_CONFLICT'):
        service.submit(project, 'work', 'owner', **{**kwargs, 'attributes': {}}, request_key='network-retry')
    newer = service.configure(project, 'work', 'owner', base_revision=source_revision, entity=entity('later', 99))
    run_worker(service.store.root, once=True, job_id=job_id)
    status = service.read_job(project, job_id, 'owner')
    assert status['status'] == 'COMPLETE', status
    saved = service.read_job(project, job_id, 'owner', result=True)
    assert saved['revision'] == source_revision
    assert saved['manifest']['provenance']['experiment_revision']['revision'] == source_revision
    assert saved['result']['data']['steps']['read']['output']['value'] == {'value': 7}
    assert service.read(project, 'work', 'owner')['revision'] == newer['revision']
    assert service.read(project, 'main', 'owner')['revision'] == revision
    # A fresh service can reopen the result without running the model again.
    restored = ProjectService(database, ProjectStore(service.store.root), jobs=service.jobs)
    assert restored.read_job(project, job_id, 'owner', result=True) == saved
    service.set_member(project, 'owner', 'limited', role='operator', read_paths=['/items/input'], write_paths=[])
    with pytest.raises(PlannerError, match='PROJECT_FORBIDDEN'):
        service.submit(project, 'work', 'limited', **kwargs, request_key='forbidden')
    with pytest.raises(PlannerError, match='PROJECT_FORBIDDEN'):
        service.read_job(project, job_id, 'limited', result=True)


def test_catalogue_search_is_literal_case_insensitive_and_scoped(service):
    owned = service.create('owner', title='Антенна А_7%')['project_id']
    invited = service.create('colleague', title='Антенна Б_7%')['project_id']
    private = service.create('stranger', title='Антенна В_7%')['project_id']
    service.set_member(invited, 'colleague', 'owner', role='reader', write_paths=[])
    matches = service.list('owner', search='антенна')
    assert {row['id'] for row in matches} == {owned, invited}
    assert [row['id'] for row in service.list('owner', search='_7%', group='invited')] == [invited]
    assert [row['id'] for row in service.list('owner', search=owned.upper(), group='own')] == [owned]
    assert service.list('owner', search=private) == []
    assert service.list('owner', search='_8%') == []
