"""Remove only a chosen run from a temporary project and its shared publication store."""

import json

import pytest

from aps_app.jobs.worker import run_worker
from planner.domain import EngineProfile, PipelineDefinition
from planner.domain.jobs.publications import validate_publications

from .test_project_http import clients

__all__ = ['clients']


@pytest.fixture
def experiment(clients):
    app, sessions = clients
    owner = sessions['owner']
    created = owner.post('/api/v1/projects', json={}).raise_for_status().json()
    project, revision = created['project_id'], created['revision']
    root = '/api/v1/projects/' + project
    owner.post(root + '/personal-branch', json={}).raise_for_status()
    data = {'type': 'DataProduct', 'name': 'input', 'format_id': 'test', 'data': {'value': 4}}
    graph = PipelineDefinition(name='graph', profile=EngineProfile(name='explicit'), steps={
        'read': {'operation': 'inspect', 'obj': '@input', 'get': 'data'}}).to_dict()
    for item in (data, graph):
        revision = owner.post(root + '/branches/work/configure',
            json={'base_revision': revision, 'entity': item}).raise_for_status().json()['revision']
    def submit(key):
        return owner.post(root + '/branches/work/jobs', json={
            'revision': revision, 'operation': 'run_pipeline', 'object_name': 'graph',
            'attributes': {'bindings': {'input': 'input'}}},
            headers={'Idempotency-Key': key}).raise_for_status().json()['job_id']
    return app, sessions, project, root, revision, submit


def test_delete_removes_selected_publication_and_keeps_shared_data(experiment, monkeypatch):
    app, sessions, project, root, revision, submit = experiment
    owner, stranger = sessions['owner'], sessions['stranger']
    store = app.state.store
    first, other = submit('first'), submit('other')
    uri = root + '/jobs/' + first
    destination = uri + '/result?revision=' + revision
    assert not owner.delete(destination).is_success
    for job in (first, other):
        run_worker(store.root, once=True, job_id=job)
    previous = owner.get(uri + '/result').raise_for_status().json()
    other_uri = root + '/jobs/' + other + '/result'
    retained = owner.get(other_uri).raise_for_status().json()
    assert stranger.delete(destination).status_code == 404
    owner.put(root + '/members/stranger', json={'role':'editor', 'capabilities':['read','edit','run']}).raise_for_status()
    assert stranger.delete(destination).status_code == 403
    assert owner.delete(uri + '/result?revision=wrong').status_code == 409
    assert owner.get(uri + '/result').json() == previous
    directory = store.project_path(project)
    journals = [run['manifest']['journal_sha256'] for run in (previous, retained)]
    original = (directory / 'project.json').read_bytes()
    with monkeypatch.context() as mock:
        def fail(*args):
            raise OSError('injected move failure')
        mock.setattr(store, 'artifact_path', fail)
        with pytest.raises(OSError, match='injected move failure'):
            owner.delete(destination)
    assert (directory / 'project.json').read_bytes() == original
    assert (directory / 'runs' / first / 'output-project.json').is_file()
    assert owner.get(uri).json()['status'] == 'COMPLETE'
    removed = owner.delete(destination)
    assert removed.is_success, removed.text
    assert owner.delete(destination).is_success
    assert owner.get(uri).json()['status'] == 'DELETED'
    assert owner.get(uri + '/result').status_code == 404
    assert owner.get(other_uri).json() == retained
    assert submit('first') == first
    assert [r['id'] for r in owner.get(root + '/branches/work/runs').json()['runs']] == [other]
    project_data = store.open(project)
    assert first not in project_data.get_all()
    assert other in validate_publications(project_data)
    assert not (store.project_path(project) / 'runs' / first / 'output-project.json').exists()
    assert owner.delete(other_uri + '?revision=' + revision).is_success
    assert not validate_publications(store.open(project))
    for sha in journals:
        assert not (directory / 'objects' / 'sha256' / sha[:2] / sha).exists()
    assert owner.get(root + '/branches/work').json()['project']['items']['input']['data']['value'] == 4


def test_linked_result_cannot_be_removed(experiment):
    app, sessions, project, root, revision, submit = experiment
    owner, job = sessions['owner'], submit('linked')
    run_worker(app.state.store.root, once=True, job_id=job)
    target = root + '/jobs/' + job + '/result'
    saved = owner.get(target).raise_for_status().json()
    workspace = owner.post(root + '/workspaces', json={'branch_id':'work', 'revision':revision, 'graph_name':'graph'}).raise_for_status().json()
    files = root + '/workspaces/' + workspace['id'] + '/files'
    links = {'main.py':{'chosen':{'data':{'source':{'job_id':job,'revision':revision,'step':'read'}}}}}
    owner.post(files, json={'version':workspace['version'], 'changes':{'.aps-editor/inputs.json':json.dumps(links)}},
               headers={'Idempotency-Key':'link'}).raise_for_status()
    blocked = owner.delete(target + '?revision=' + revision)
    assert blocked.status_code == 409 and 'IDE' in blocked.json()['message']
    assert owner.get(target).json() == saved
    current = owner.get(root + '/workspaces/' + workspace['id']).raise_for_status().json()
    owner.post(files, json={'version': current['version'], 'changes': {'.aps-editor/inputs.json': None}},
               headers={'Idempotency-Key':'unlink'}).raise_for_status()
    # A recorded experiment must stay reproducible even after the IDE input is unlinked.
    reference = {'type':'DataProduct', 'name':'source', 'format_id':'test', 'data':{'job_id':job}}
    configured = owner.post(root + '/branches/work/configure',
        json={'base_revision':revision, 'entity':reference}).raise_for_status().json()
    assert configured['status'] == 'accepted'
    blocked = owner.delete(target + '?revision=' + revision)
    assert blocked.status_code == 409 and 'версия проекта' in blocked.json()['message']
    assert owner.get(target).json() == saved
