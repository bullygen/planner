"""Private code heads, durable conflicts and atomic graph/code/job publication."""

import io
import zipfile
from concurrent.futures import ThreadPoolExecutor

import pytest
from aps_app.adapters.web.api import check_server_input_paths
from aps_app.db.schema import workspace_requests, workspace_runs, workspaces
from aps_app.projects.service import ProjectService
from aps_app.workspaces.service import Workspaces
from sqlalchemy import select

from planner.domain import ArtifactRef, EngineProfile, PipelineDefinition
from planner.errors import PlannerError
from planner.storage.local_project_store import ProjectStore


@pytest.fixture
def workspace(database, tmp_path):
    projects = ProjectService(database, ProjectStore(tmp_path / 'data'), plugins=())
    source = projects.create('owner')
    project, revision = source['project_id'], source['revision']
    projects.fork(project, revision, 'work', 'owner')
    data = projects.configure(project, 'work', 'owner', base_revision=revision,
        entity={'type': 'DataProduct', 'name': 'input', 'format_id': 'fixture', 'data': {'value': 7}})
    graph = PipelineDefinition(name='graph', profile=EngineProfile(name='explicit'), steps={
        'read': {'operation': 'inspect', 'obj': '@input', 'get': 'data'}})
    accepted = projects.configure(project, 'work', 'owner', base_revision=data['revision'], entity=graph.to_dict())
    service = Workspaces(projects)
    ws = service.create(project, 'work', 'owner', revision=accepted['revision'], graph_name='graph')
    return service, project, ws


def edit(service, project, ws, *, name='graph_copy', key='edit'):
    source = service.read_file(project, 'owner', ws['id'], 'workflow.py')['text']
    text = '# Keep my manual comment\n' + source.replace("'name': 'graph'", "'name': " + repr(name))
    result = service.save(project, 'owner', ws['id'], version=ws['version'], changes={'workflow.py': text}, request_key=key)
    assert result['status'] == 'saved', result
    return text, result['version']


def test_files_are_private_and_invalid_python_does_not_replace_project(workspace):
    service, project, ws = workspace
    assert service.create(project, 'work', 'owner', revision=ws['base_revision'], graph_name='graph')['id'] == ws['id']
    saved = service.save(project, 'owner', ws['id'], version=1, changes={'workflow.py': 'unfinished('}, request_key='bad')
    assert saved['status'] == 'saved'
    failed = service.apply(project, 'owner', ws['id'], version=2, base_revision=ws['base_revision'], graph_name='copy',
        bindings={'input': 'input'}, request_key='apply-bad', source_guard=check_server_input_paths)
    assert failed['status'] == 'invalid'
    assert service.projects.read(project, 'work', 'owner')['revision'] == ws['base_revision']
    assert service.read_file(project, 'owner', ws['id'], 'workflow.py')['text'] == 'unfinished('
    service.projects.set_member(project, 'owner', 'other', role='editor')
    with pytest.raises(PlannerError, match='WORKSPACE_NOT_FOUND'):
        service.read(project, 'other', ws['id'])
    service.projects.set_member(project, 'owner', 'limited', role='editor', read_paths=['/items/graph'], write_paths=['/items/graph'])
    with pytest.raises(PlannerError, match='PROJECT_FORBIDDEN'):
        service.create(project, 'work', 'limited', revision=ws['base_revision'], graph_name='graph')


def test_named_git_history_is_private_paged_and_replayable(workspace):
    service, project, ws = workspace
    identity = (project, 'owner', ws['id'])
    request = dict(version=1, changes={'readme.md': 'Первая версия'}, request_key='commit', message='Добавить описание')
    saved = service.save(*identity, **request)
    assert service.save(*identity, **request) == saved
    with pytest.raises(PlannerError, match='IDEMPOTENCY_CONFLICT'):
        service.save(*identity, **(request | {'message': 'Другое сообщение'}))
    commit = saved['code_commit']
    removed = service.save(*identity, version=2, changes={'readme.md': None}, request_key='remove', message='Удалить описание')
    head = removed['code_commit']
    page = service.history(*identity, limit=1)
    assert page['commits'][0]['message'] == 'Удалить описание' and page['next'] == commit
    page = service.history(*identity, revision=page['next'], limit=1)
    assert page['commits'][0]['message'] == 'Добавить описание' and page['next'] == ws['head_commit']
    assert service.git_revision(*identity, head)['changes'] == [{'path': 'readme.md', 'before': True, 'after': False}]
    assert service.read_file(*identity, 'readme.md', revision=commit)['text'] == 'Первая версия'
    service.projects.set_member(project, 'owner', 'other', role='editor')
    with pytest.raises(PlannerError, match='WORKSPACE_NOT_FOUND'):
        service.history(project, 'other', ws['id'])
    with pytest.raises(PlannerError, match='WORKSPACE_FILE_NOT_FOUND'):
        service.git_revision(*identity, '0' * 40)


def test_concurrent_saves_keep_losing_text_and_same_key_is_idempotent(workspace):
    service, project, ws = workspace
    def save(number):
        return service.save(project, 'owner', ws['id'], version=1,
            changes={'note.py': '# author ' + str(number)}, request_key='save-' + str(number))
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(save, range(2)))
    assert sorted(row['status'] for row in results) == ['conflict', 'saved']
    for number, result in enumerate(results):
        assert save(number) == result
        draft = service.draft(project, 'owner', ws['id'], result['request_id'])
        assert draft['payload']['changes']['note.py'] == '# author ' + str(number)
    with pytest.raises(PlannerError, match='IDEMPOTENCY_CONFLICT'):
        service.save(project, 'owner', ws['id'], version=1, changes={'note.py': 'other'}, request_key='save-0')


@pytest.mark.parametrize('path', ['../escape.py', '/etc/secret', '.git/config', 'a/.git/hooks/x', '.aps/credential',
                                  'a/../b.py', 'a//b.py', 'a\\b.py', 'a\nb.py'])
def test_unsafe_paths_are_durable_rejections(workspace, path):
    service, project, ws = workspace
    result = service.save(project, 'owner', ws['id'], version=1, changes={path: 'never executed'}, request_key='bad-path')
    assert result['status'] == 'invalid' and result['code'] == '1656_WORKSPACE_PATH_INVALID'
    assert service.read(project, 'owner', ws['id'])['version'] == 1


def test_legacy_workspace_bindings_survive_graph_copy_and_respect_input_acl(workspace):
    import json
    from aps_app.db.schema import revisions
    from sqlalchemy import update

    service, project, ws = workspace
    _, version = edit(service, project, ws)
    saved = service.apply(project, 'owner', ws['id'], version=version, base_revision=ws['base_revision'],
                         graph_name='graph_copy', bindings={'input':'input'}, request_key='publish-graph',
                         source_guard=check_server_input_paths)
    projects = service.projects
    rev = saved['revision']
    bindings = {'input':'input'}
    assert projects.read_bindings(project,'work','owner',object_name='graph_copy')['bindings'] == bindings
    with projects.database.transaction(write=True) as conn:
        row = projects._revision(conn, project, rev)
        refs = json.loads(row['source_refs'])
        doc = json.loads(projects.store.read_artifact(project,ArtifactRef.from_dict(refs['graph_copy'])))
        assert doc.pop('bindings') == bindings
        refs['graph_copy'] = projects.store.put_artifact(project,json.dumps(doc).encode(),role='workflow-source').to_dict()
        conn.execute(update(revisions).where(revisions.c.project_id==project,revisions.c.id==rev).values(source_refs=json.dumps(refs)))
    assert projects.read_bindings(project,'work','owner',object_name='graph_copy')['bindings'] == bindings
    projects.set_member(project,'owner','reader',role='reader',read_paths=['/items/graph_copy'],write_paths=[])
    assert projects.read_bindings(project,'work','reader',object_name='graph_copy')['bindings'] == {}
    src = projects.read_source(project,'work','owner',object_name='graph_copy')
    child = projects.configure(project,'work','owner',base_revision=rev,source_origin='graph_copy',
                               entity=src['entity'] | {'name':'next-graph'},request_key='copy-graph')
    assert child['status'] == 'accepted'
    assert projects.read_source(project,'work','owner',object_name='next-graph')['bindings'] == bindings


def test_apply_uses_existing_revision_and_retains_git_identity(workspace):
    service, project, ws = workspace
    text, version = edit(service, project, ws)
    validated = service.validate(project, 'owner', ws['id'], version=version, base_revision=ws['base_revision'],
        bindings={'input': 'input'}, source_guard=check_server_input_paths)
    assert validated['entity']['name'] == 'graph_copy'
    kwargs = {'version': version, 'base_revision': ws['base_revision'], 'graph_name': 'graph_copy',
        'bindings': {'input': 'input'}, 'request_key': 'apply', 'source_guard': check_server_input_paths}
    result = service.apply(project, 'owner', ws['id'], **kwargs)
    assert result['status'] == 'accepted', result
    again = service.apply(project, 'owner', ws['id'], **kwargs)
    assert again == result
    source = service.projects.read_source(project, 'work', 'owner', object_name='graph_copy')
    assert source['source_text'] == text and source['workspace']['code_commit'] == validated['code_commit']
    assert service.projects.store.read_artifact(project, ArtifactRef.from_dict(source['workspace']['source_ref'])).decode() == text
    archive = zipfile.ZipFile(io.BytesIO(service.export(project, 'owner', ws['id'])))
    assert archive.read('workflow.py').decode() == text
    assert set(archive.namelist()) == {'workflow.py', '.aps/workspace.json'}


def test_file_to_directory_change_is_order_independent(workspace):
    service, project, ws = workspace
    first = service.save(project, 'owner', ws['id'], version=1, changes={'module': 'old'}, request_key='first')
    second = service.save(project, 'owner', ws['id'], version=first['version'],
        changes={'module/new.py': '# new', 'module': None}, request_key='replace')
    assert second['status'] == 'saved', second
    assert service.read_file(project, 'owner', ws['id'], 'module/new.py')['text'] == '# new'


def test_code_edit_race_rolls_back_project_publication(workspace, monkeypatch):
    service, project, ws = workspace
    _, version = edit(service, project, ws)
    original = service.projects.configure
    def race(*args, **kwargs):
        service.save(project, 'owner', ws['id'], version=version, changes={'note.md': 'concurrent'}, request_key='race')
        return original(*args, **kwargs)
    monkeypatch.setattr(service.projects, 'configure', race)
    result = service.apply(project, 'owner', ws['id'], version=version, base_revision=ws['base_revision'],
        graph_name='graph_copy', bindings={'input': 'input'}, request_key='apply-race', source_guard=check_server_input_paths)
    assert result['status'] == 'conflict' and result['code'] == '1645_WORKSPACE_CONFLICT'
    assert service.projects.read(project, 'work', 'owner')['revision'] == ws['base_revision']


def test_publication_failure_rolls_back_workspace_and_project_then_retry_recovers(workspace, monkeypatch):
    from aps_app.workspaces.service import WorkspacePublication
    service, project, ws = workspace
    _, version = edit(service, project, ws)
    original = WorkspacePublication.accepted
    def crash(self, *args):
        original(self, *args)
        raise OSError('injected publication failure')
    monkeypatch.setattr(WorkspacePublication, 'accepted', crash)
    kwargs = {'version': version, 'base_revision': ws['base_revision'], 'graph_name': 'graph_copy',
        'bindings': {'input': 'input'}, 'request_key': 'atomic', 'source_guard': check_server_input_paths}
    with pytest.raises(OSError, match='injected'):
        service.apply(project, 'owner', ws['id'], **kwargs)
    assert service.projects.read(project, 'work', 'owner')['revision'] == ws['base_revision']
    assert service.read(project, 'owner', ws['id'])['version'] == version
    monkeypatch.setattr(WorkspacePublication, 'accepted', original)
    assert service.apply(project, 'owner', ws['id'], **kwargs)['status'] == 'accepted'


def test_job_submission_is_atomic_pinned_and_uses_existing_worker(workspace, monkeypatch):
    from aps_app.jobs.job_manager import JobManager
    from aps_app.jobs.queue_store import SQLQueueStore
    from aps_app.jobs.worker import run_worker
    service, project, ws = workspace
    projects = service.projects
    projects.jobs = JobManager(projects.store, queue_store=SQLQueueStore(projects.database))
    monkeypatch.setenv('APS_DATABASE_URL', projects.database.engine.url.render_as_string(hide_password=False))
    kwargs = {'version': 1, 'bindings': {'input': 'input'}, 'budget': None, 'environment': None, 'request_key': 'run'}
    result = service.submit(project, 'owner', ws['id'], **kwargs)
    assert service.submit(project, 'owner', ws['id'], **kwargs)['job_id'] == result['job_id']
    service.save(project, 'owner', ws['id'], version=1, changes={'workflow.py': 'broken('}, request_key='later')
    assert service.submit(project, 'owner', ws['id'], **kwargs)['job_id'] == result['job_id']
    with pytest.raises(PlannerError, match='WORKSPACE_UNAPPLIED'):
        service.submit(project, 'owner', ws['id'], **{**kwargs, 'version': 2, 'request_key': 'new'})
    run_worker(projects.store.root, once=True, job_id=result['job_id'])
    saved = service.job(project, 'owner', ws['id'], result['job_id'], result=True)
    assert saved['result']['data']['steps']['read']['output']['value'] == {'value': 7}
    context = saved['manifest']['provenance']['experiment_revision']['workspace']
    assert context['workspace_id'] == ws['id'] and context['code_commit'] == ws['head_commit']
    with projects.database.transaction() as connection:
        assert len(connection.execute(select(workspace_runs)).all()) == 1
        assert connection.execute(select(workspaces.c.applied_revision)).scalar_one() == ws['base_revision']
        assert connection.execute(select(workspace_requests.c.status).where(workspace_requests.c.request_key == 'run')).scalar_one() == 'submitted'
