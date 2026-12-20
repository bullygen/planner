"""Use the operator's workspace routines from an external project client."""

import json
from pathlib import Path

from .test_mcp import call, conflict, endpoint, request

__all__ = ['endpoint']


def complete(client, token, name, /, **options):
    page = call(client, token, name, **options)
    if 'content' not in page or 'truncated' not in page:
        return page
    text, checksum = page['content'], page['sha256']
    while page['truncated']:
        page = call(client, token, name, offset=page['next_offset'], **options)
        assert page['sha256'] == checksum
        text += page['content']
    return text if name == 'read.file' else json.loads(text)


def issue(client, project, scopes):
    return client.post('/api/v1/tokens/mcp', json={'project_id': project['project_id'],
        'agent_id': 'other', 'scopes': scopes}).raise_for_status().json()


def denied(client, token, name, **kwargs):
    result = request(client, token, name, **kwargs)
    assert result['isError']
    return result['content'][0]['text']


def test_operator_program_and_git_use_the_same_files_as_the_ide(endpoint, monkeypatch):
    _, client, _, _ = endpoint
    project = client.post('/api/v1/projects', json={'example': 'S02'}).raise_for_status().json()
    token = issue(client, project, ['read', 'edit', 'run'])
    base = project['revision']
    ws = call(client, token, 'write.workspace', branch_id='work', revision=base, graph_name=project['graph'])
    key = {'workspace_id': ws['id']}

    def use(name, **args):
        return complete(client, token, name, **key, **args)

    assert use('read.file', path='main.py') == Path('tutorials/scenarios/S02/main.py').read_text(encoding='utf-8')
    original = use('read.file', path='world.py')
    assert '1000.0 * u.Jy' in original
    changed = {'world.py': original.replace('1000.0 * u.Jy', '1.8 * u.kJy') + '\n# Saved by scientist\n'}
    save = use('write.files', version=ws['version'], changes=changed, request_key='save')
    version = save['version']
    assert use('read.workspace')['version'] == version
    commit = use('read.workspace_history', limit=1)['commits'][0]['commit']
    assert use('read.commit', commit=commit)['parent'] == ws['head_commit']
    draft = conflict(client, token, 'write.files', **key, version=ws['version'], changes={'world.py': 'draft'}, request_key='old')
    assert use('read.workspace_draft', request_id=draft['request_id'])['payload']['changes']['world.py'] == 'draft'
    checked = use('validate.workspace', version=version, base_revision=base)
    assert checked['status'] == 'valid' and checked['code_commit'] == commit
    assert 'main.py' in checked['source_files'] and 'world.py' in checked['source_files']
    applied = use('write.workflow_apply', version=version, graph_name=project['graph'],
                  bindings=checked['bindings'], base_revision=base, request_key='publish')
    assert applied['status'] == 'accepted'
    root = '/api/v1/projects/' + project['project_id']
    assert client.get(root + '/branches/work').json()['revision'] == applied['revision']
    assert '1.8 * u.kJy' in client.get(root + '/workspaces/' + ws['id'] + '/file', params={'path': 'world.py'}).json()['text']
    options = dict(version=applied['workspace_version'], request_key='launch')
    read = issue(client, project, ['read'])
    assert 'TOKEN_SCOPE' in denied(client, read, 'submit.workspace', **key, **options)
    submitted = use('submit.workspace', **options)
    assert use('submit.workspace', **options) == submitted
    assert 'branch_id=work' in submitted['queue_url']
    receipt = call(client, read, 'monitor.receipt', key='launch')
    assert receipt['job_id'] == submitted['job_id'] and receipt['run_ref'] == submitted['run_ref']
    assert use('monitor.workspace_jobs')['jobs'][0]['id'] == submitted['job_id']
    assert use('monitor.workspace_job', job_id=submitted['job_id'])['status'] == 'QUEUED'
    monkeypatch.setattr('aps_app.projects.service.MAX_AGENT_JOBS', 1)
    assert '1049_RESOURCE_REQUEST_EXCEEDS_QUOTA' in denied(client, token, 'submit.workspace', **key,
        version=applied['workspace_version'], request_key='excess')
    assert use('submit.workspace', **options) == submitted
    assert len(use('monitor.workspace_jobs')['jobs']) == 1


def test_published_data_is_available_to_the_workspace_owner_only(endpoint):
    import base64

    from aps_app.jobs.worker import run_worker

    from planner.domain import PipelineDefinition

    app, client, project, token = endpoint
    call(client, token, 'write.branch', revision=project['revision'], branch_id='work', request_key='fork')
    data = call(client, token, 'write.configuration', branch_id='work', base_revision=project['revision'],
                entity={'type': 'DataProduct', 'name': 'raw', 'format_id': 'fixture', 'data': {'seconds': 17}},
                request_key='input')
    graph = PipelineDefinition(name='graph', steps={
        'read': {'operation': 'inspect', 'obj': '@input', 'get': 'data'}}).to_dict()
    accepted = call(client, token, 'write.configuration', branch_id='work', base_revision=data['revision'],
                    entity=graph, request_key='graph')
    ws = call(client, token, 'write.workspace', branch_id='work', revision=accepted['revision'], graph_name='graph')
    key = {'workspace_id': ws['id']}
    submitted = call(client, token, 'submit.workspace', **key, version=ws['version'],
                     bindings={'input': 'raw'}, request_key='run')
    job_id = submitted['job_id']
    run_worker(app.state.store.root, once=True, job_id=job_id)
    result = complete(client, token, 'monitor.workspace_job', **key, job_id=job_id, result=True)
    identity = result['manifest']['provenance']['experiment_revision']
    assert identity['agent_id'] == 'other' and identity['workspace']['code_commit'] == ws['head_commit']
    run = call(client, token, 'search.script_inputs', **key)['runs'][0]
    assert run['job_id'] == job_id
    item = call(client, token, 'search.script_inputs', **key, job_id=job_id)['outputs'][0]
    chosen = {'observation': dict(job_id=job_id, step=item['step'], variant=item['variant'], revision=run['revision'])}
    inputs = call(client, token, 'read.analysis_inputs', **key, results=chosen)
    assert json.loads(base64.b64decode(inputs['observation']['bytes'])) == {'seconds': 17}
    assert len(call(client, token, 'monitor.workspace_jobs', **key)['jobs']) == 1
    assert 'TOKEN_SCOPE' in denied(client, issue(client, project, ['read']), 'read.analysis_inputs', **key, results=chosen)
    owner = app.state.auth.resolve_user('owner')['user_id']
    app.state.auth.create_user('other', 'mcp-fixture-long-password', 'viewer')
    other = app.state.auth.resolve_user('other')['user_id']
    app.state.project_service.set_member(project['project_id'], owner, other, role='editor')
    login = client.post('/api/session/login', json={'username': 'other', 'password': 'mcp-fixture-long-password'}).json()
    client.headers['x-csrf-token'] = login['csrf_token']
    stranger = issue(client, project, ['read', 'edit'])
    assert 'WORKSPACE_NOT_FOUND' in denied(client, stranger, 'read.analysis_inputs', **key, results=chosen)
    assert 'WORKSPACE_NOT_FOUND' in denied(client, stranger, 'read.workspace', **key)


def test_workspace_text_replacement_keeps_unseen_pages_and_replays_the_same_edit(endpoint):
    _, client, project, token = endpoint
    call(client, token, 'write.branch', revision=project['revision'], branch_id='work', request_key='fork')
    ws = call(client, token, 'write.workspace', branch_id='work', revision=project['revision'])
    key = {'workspace_id': ws['id']}
    original = "gain = 4\n" + "# physics\n" * 2500
    saved = call(client, token, 'write.files', **key, version=ws['version'], changes={'analysis.py': original},
                 request_key='file')
    page = call(client, token, 'read.file', **key, path='analysis.py')
    assert page['truncated'] and page['code_commit'] == saved['code_commit']
    args = dict(**key, version=page['version'], path='analysis.py', code_commit=page['code_commit'], after='gain = 7', sha256=page['sha256'])
    for before in ('', 'absent', '# physics'):
        assert 'WORKSPACE_REPLACEMENT_AMBIGUOUS' in denied(client, token, 'write.replace', **args, before=before, request_key='no' + str(len(before)))
    edit = dict(**args, before='gain = 4', request_key='gain')
    response = call(client, token, 'write.replace', **edit)
    assert response['status'] == 'saved' and response['version'] == page['version'] + 1
    assert call(client, token, 'write.replace', **edit) == response
    assert complete(client, token, 'read.file', **key, path='analysis.py') == original.replace('gain = 4', 'gain = 7')
    stale = dict(edit, version=response['version'], request_key='stale')
    assert 'REVISION_CONFLICT' in denied(client, token, 'write.replace', **stale)


def test_board_sketch_and_merge_share_the_editors_private_history(endpoint):
    from planner.domain import PipelineDefinition
    _, client, project, token = endpoint
    call(client, token, 'write.branch', revision=project['revision'], branch_id='work', request_key='fork')
    graph = PipelineDefinition(name='case', steps={
        'look': {'operation': 'inspect', 'obj': None, 'get': 'name'}}).to_dict()
    first = call(client, token, 'write.configuration', branch_id='work', base_revision=project['revision'],
                 entity=graph, request_key='first')
    ws = call(client, token, 'write.workspace', branch_id='work', revision=first['revision'], graph_name='case')

    def use(name, **args):
        return complete(client, token, name, workspace_id=ws['id'], **args)

    world = {'type': 'DataProduct', 'name': 'experiment', 'format_id': 'experiment-system-1.0', 'data': {
        'system_id': 'array', 'components': [], 'connections': [], 'model_bindings': [], 'mounts': []}}
    sketch = use('write.sketch', version=ws['version'], revision=first['revision'], world=world, graph=graph,
                 bindings={}, positions={'look': [55, 60]}, world_positions={}, request_key='sketch')
    assert sketch['status'] == 'saved'
    board = use('read.sketch')
    assert board['positions']['look'] == [55, 60] and board['world']['name'] == 'experiment'
    graph['steps']['look']['get'] = 'type'
    second = call(client, token, 'write.configuration', branch_id='work', base_revision=first['revision'], entity=graph,
                  source_origin='case', request_key='second')
    preview = use('write.merge_preview', version=board['version'], target_revision=second['revision'],
                  target_graph='case', request_key='compare')
    assert preview['status'] == 'ready'
    result = use('read.merge_file', merge_id=preview['request_id'], path='workflow.py')
    assert "'type'" in result['merged']
    merged = use('write.merge_apply', version=board['version'], merge_id=preview['request_id'],
                 resolutions={}, request_key='merge')
    assert merged['status'] == 'merged'
    assert use('read.sketch')['positions'] == board['positions']
