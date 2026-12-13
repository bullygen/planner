"""Independent project copies retain permitted versions, owned data and source."""

from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import select

from aps_app.projects.code.managed import generate
from aps_app.db.schema import project_forks, projects
from planner.errors import PlannerError
from .test_projects import entity, service, workspace
from .test_workflow_sources import graph
from .test_prepared_inputs import adopt, preparation, preview

__all__ = ['service', 'preparation']


def test_public_copy_links_only_declared_artifacts_and_retains_accepted_source(service, monkeypatch):
    source, base = workspace(service)
    store = service.store
    data = store.put_artifact(source, b'X' * (2 * 1024**2), role='measurement', media_type='application/octet-stream')
    unrelated = store.put_artifact(source, b'Unpublished private bytes', role='private')
    store.upload(source, 'private-notes.txt', b'private')
    added = service.configure(source, 'work', 'owner', base_revision=base,
                              entity=entity() | {'artifacts': {'signal': data.to_dict()}})
    code = '# Own accepted source\n' + generate(graph()).text + '\n# Outside the graph\n'
    accepted = service.configure(source, 'work', 'owner', base_revision=added['revision'], entity={'name': 'graph'},
        source_text=code, code_edit=True, bindings={})['revision']
    private = service.configure(source, 'work', 'owner', base_revision=accepted, entity=entity('unpublished'))['revision']
    service.set_visibility(source, 'owner', revision=accepted, version=0)
    read = store.read_artifact
    def bounded_read(project, reference):
        assert reference.sha256 != data.sha256, 'Fork should link large scientific inputs directly'
        return read(project, reference)
    monkeypatch.setattr(store, 'read_artifact', bounded_read)
    options = dict(revision=accepted, title='My copy', request_key='copy')
    with ThreadPoolExecutor(max_workers=2) as pool:
        a, b = pool.map(lambda _: service.copy_project(source, 'visitor', **options), range(2))
    assert a == b and a['source_revision'] == accepted and a['project_id'] != source
    target = a['project_id']
    assert service.visibility(target, 'visitor')['revision'] is None
    assert service.list('visitor')[0]['source_project'] == source
    assert store.project_path(target).joinpath(data.relative_path).samefile(store.project_path(source) / data.relative_path)
    assert not (store.project_path(target) / unrelated.relative_path).exists()
    assert list((store.project_path(target) / 'files').iterdir()) == []
    assert service.read_source(target, 'main', 'visitor', object_name='graph')['source_text'] == code
    visible = service.read(target, 'main', 'visitor')['project']['items']
    assert 'unpublished' not in visible and visible['input']['artifacts']['signal'] == data.to_dict()
    with pytest.raises(PlannerError, match='PROJECT_NOT_FOUND'):
        service.read(target, 'main', 'owner')
    with pytest.raises(PlannerError, match='PROJECT_NOT_FOUND'):
        service.copy_project(source, 'visitor', **(options | {'revision': private, 'request_key': 'later'}))
    service.set_visibility(source, 'owner', revision=None, version=1)
    assert service.copy_project(source, 'visitor', **options) == a
    service.fork(target, a['revision'], 'edit', 'visitor')
    result = service.configure(target, 'edit', 'visitor', base_revision=a['revision'], entity=entity('changed-here'))
    assert result['status'] == 'accepted' and service.read(source, 'work', 'owner')['revision'] == private


def test_private_copy_requires_specific_permission_and_resumes_only_the_same_reserved_target(service, monkeypatch):
    source, base = workspace(service)
    info = dict(title='Independent', revision=base, request_key='retry')
    service.set_member(source, 'owner', 'editor', role='editor')
    with pytest.raises(PlannerError, match='PROJECT_FORBIDDEN'):
        service.copy_project(source, 'editor', **info)
    service.set_member(source, 'owner', 'editor', role='reader', capabilities=['read', 'fork.project'])
    previous = service._event
    def crash(connection, project_id, *args, **kwargs):
        if project_id != source:
            raise OSError('Injected failure after disk save')
        return previous(connection, project_id, *args, **kwargs)
    monkeypatch.setattr(service, '_event', crash)
    with pytest.raises(OSError, match='Injected'):
        service.copy_project(source, 'editor', **info)
    with service.database.transaction() as connection:
        target = connection.execute(select(project_forks.c.target)).scalar_one()
        assert connection.execute(select(projects.c.ready).where(projects.c.id == target)).scalar_one() == 0
    assert target not in [p['id'] for p in service.list('editor')] and service.is_managed(target)
    monkeypatch.setattr(service, '_event', previous)
    service.set_member(source, 'owner', 'editor', role='reader', read_paths=['/items/object'], capabilities=['read', 'fork.project'])
    with pytest.raises(PlannerError, match='PROJECT_FORBIDDEN'):
        service.copy_project(source, 'editor', **info)
    service.set_member(source, 'owner', 'editor', role='reader', capabilities=['read', 'fork.project'])
    assert service.copy_project(source, 'editor', **info)['project_id'] == target
    with pytest.raises(PlannerError, match='IDEMPOTENCY_CONFLICT'):
        service.copy_project(source, 'editor', **(info | {'title': 'Different'}))


def test_copied_prepared_world_opens_its_own_files_after_publication_is_removed(preparation):
    ws, source, _, produce = preparation
    workspace, job = produce()
    accepted = adopt(ws, source, workspace, preview(ws, source, workspace, job))
    ws.projects.set_visibility(source, 'owner', revision=accepted['revision'], version=0)
    copy = ws.projects.copy_project(source, 'colleague', revision=accepted['revision'], title='More observations', request_key='copy')
    target, revision = copy['project_id'], copy['revision']
    ws.projects.set_visibility(source, 'owner', revision=None, version=1)
    ws.projects.fork(target, revision, 'work', 'colleague')
    origin = ws.projects.read_preparation(target, 'work', 'colleague', revision=revision, object_name='world')
    assert origin['job_id'] == job and origin['origin_project'] == source and origin['origin_manifest_sha256']
    local = ws.create(target, 'work', 'colleague', revision=revision, graph_name='', prepared_object='world')
    program = ws.generator_state(target, 'colleague', local['id'], base_revision=revision, object_name='world')
    assert program['source_job'] == job and program['configuration']['entrypoint'] == 'prepare.py'
    assert "Path(" in ws.read_file(target, 'colleague', local['id'], 'prepare.py')['text']


def test_fork_reuses_tables_from_selected_revision_after_installation_replacement(service):
    from planner.storage.model_inputs import model_files
    from planner.plugins.twin.spacecraft.soap_storage import recorded_inputs
    source, base = workspace(service)
    store = service.store
    catalogue = store.projects/'model-inputs/models/soap/Files'
    catalogue.mkdir(parents=True)
    table = catalogue/'eop.txt'
    table.write_bytes(b'first scientific table')
    physical = {'name': source, 'data': {'soap_payload': {}}}
    assert model_files({}) == {}
    assert model_files({}, include_unused=True) == model_files(physical) == {'soap': {}}
    old = model_files(physical, store=store)['soap']
    rev = service.configure(source, 'work', 'owner', base_revision=base,
        entity=entity('world') | {'data': {'soap_payload': {'filenames': {'eop_path': table.name}}}})['revision']
    old_listing = [{'name': 'eop.txt', 'size_bytes': len(b'first scientific table')}]
    assert service.read(source, 'work', 'owner')['soap_tables'] == old_listing
    service.set_visibility(source, 'owner', revision=rev, version=0)
    table.write_bytes(b'second scientific table')
    (catalogue/'new.dat').write_bytes(b'new revision only')
    # The operator explicitly selects a new set for subsequent revisions.
    (store.project_path(source)/'models/soap/inputs.json').unlink()
    newer = service.configure(source, 'work', 'owner', base_revision=rev, entity=entity('next'))['revision']
    assert len(service.read(source, 'work', 'owner', revision=newer)['soap_tables']) == 2
    diff = service.compare_revisions(source, 'owner', before=rev, after=newer)['changes']
    assert '/model_inputs/soap/eop.txt/sha256' in {c['path'] for c in diff}
    assert service.public_snapshot(source, 'other', revision=rev)['soap_tables'] == old_listing
    service.set_member(source, 'owner', 'limited', role='reader', read_paths=['/items/world/name'])
    assert 'soap_tables' not in service.public_snapshot(source, 'limited', revision=rev)
    assert service.compare_revisions(source, 'limited', before=rev, after=newer)['changes'] == []
    fork = service.copy_project(source, 'other', revision=rev, title='Independent tables', request_key='fork-inputs')
    target = fork['project_id']
    assert recorded_inputs(store, target) == old
    assert service.read(target, 'main', 'other')['soap_tables'] == old_listing
    private_file = recorded_inputs(store, source)['new.dat']['relative_path']
    assert not (store.project_path(target)/private_file).exists()
    ref = old['eop.txt']['relative_path']
    assert (store.project_path(target)/ref).read_bytes() == b'first scientific table'
    assert (store.project_path(target)/ref).samefile(store.project_path(source)/ref)


def test_fork_of_unbound_revision_keeps_later_inputs_in_the_source(service):
    from aps_app.jobs.job_manager import JobManager
    from aps_app.jobs.queue.store import SQLQueueStore

    service.jobs = JobManager(service.store, plugins=(), queue_store=SQLQueueStore(service.database))
    source, base = workspace(service)
    base = service.configure(source, 'work', 'owner', base_revision=base, entity=graph())['revision']
    rev = service.configure(source, 'work', 'owner', base_revision=base,
        entity=entity('world') | {'data': {'soap_payload': {}}})['revision']
    service.set_visibility(source, 'owner', revision=rev, version=0)
    private = service.store.project_path(source)/'models/soap/Files'
    private.mkdir(parents=True)
    (private/'eop.txt').write_bytes(b'added after publication')
    newer = service.configure(source, 'work', 'owner', base_revision=rev, entity=entity('next'))['revision']

    def submitted_inputs(revision):
        receipt = service.submit(source, 'work', 'owner', revision=revision, operation='run_pipeline',
            object_name='graph', attributes={'bindings': {}}, request_key=revision)
        request = service.jobs.read_request(service.jobs.get(receipt['job_id']))
        assert request['provenance']['experiment_revision']['revision'] == revision
        return request['provenance']['model_inputs']

    assert submitted_inputs(rev) == {'soap': {}}
    assert submitted_inputs(newer)['soap'].keys() == {'eop.txt'}
    fork = service.copy_project(source, 'other', revision=rev, title='Empty inputs', request_key='unbound')
    assert service.public_snapshot(source, 'other', revision=rev)['soap_tables'] == []
    assert service.read(fork['project_id'], 'main', 'other')['soap_tables'] == []
    assert not (service.store.project_path(fork['project_id'])/'models/soap/inputs.json').exists()
