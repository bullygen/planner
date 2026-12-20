"""Use the operator's workspace routines from an external project client."""

import json
from pathlib import Path

from .test_mcp import call, endpoint, rpc


def complete(client, token, name, **options):
    page = call(client, token, name, **options)
    if 'content' not in page or 'truncated' not in page:
        return page
    text, checksum = page['content'], page['sha256']
    while page['truncated']:
        page = call(client, token, name, offset=page['next_offset'], **options)
        assert page['sha256'] == checksum
        text += page['content']
    return text if name == 'read_workspace_file' else json.loads(text)


def test_private_workspace_tools(endpoint):
    _, client, _, token = endpoint
    tools = {item['name']: item for item in rpc(client, token, 'tools/list').json()['result']['tools']}
    assert 'validate_workspace' in tools
    for name in ('inspect_workspace', 'workspace_history', 'read_workspace_commit', 'read_workspace_sketch',
                 'read_workspace_draft', 'read_merge_file', 'read_preparation', 'read_parameters', 'read_generator',
                 'list_workspace_runs', 'get_workspace_run', 'list_script_inputs', 'read_analysis_inputs',
                 'read_script_output', 'validate_workspace'):
        assert tools[name]['annotations']['readOnlyHint'] is True
    for name in ('replace_workspace_text', 'submit_workspace', 'save_workspace_sketch', 'preview_workspace_merge', 'apply_workspace_merge',
                 'patch_parameters', 'patch_generator', 'preview_preparation', 'apply_preparation'):
        assert tools[name]['annotations']['readOnlyHint'] is False


def issue(client, project, scopes):
    return client.post('/api/v1/tokens', json={'project_id': project['project_id'],
        'audience': 'aps-mcp-v1', 'agent_id': 'ide-test', 'scopes': scopes}).raise_for_status().json()


def denied(client, token, name, **kwargs):
    result = rpc(client, token, 'tools/call', {'name': name, 'arguments': kwargs}).json()['result']
    assert result['isError']
    return result['content'][0]['text']


def test_operator_program_and_git_use_the_same_files_as_the_ide(endpoint):
    _, client, _, _ = endpoint
    project = client.post('/api/v1/projects', json={'scenario': 'S02'}).raise_for_status().json()
    token = issue(client, project, ['read', 'edit', 'run'])
    base = project['revision']
    ws = call(client, token, 'open_workspace', branch_id='work', revision=base, graph_name=project['graph'])
    key = {'workspace_id': ws['id']}

    def use(name, **args):
        return complete(client, token, name, **key, **args)

    assert use('read_workspace_file', path='main.py') == Path('tutorials/scenarios/S02/main.py').read_text(encoding='utf-8')
    original = use('read_workspace_file', path='world.py')
    assert '1000.0 * u.Jy' in original
    changed = {'world.py': original.replace('1000.0 * u.Jy', '1.8 * u.kJy') + '\n# Saved by scientist\n'}
    save = use('save_workspace_files', version=ws['version'], changes=changed, request_key='save')
    version = save['version']
    assert use('inspect_workspace')['version'] == version
    commit = use('workspace_history', limit=1)['commits'][0]['commit']
    assert use('read_workspace_commit', commit=commit)['parent'] == ws['head_commit']
    conflict = use('save_workspace_files', version=ws['version'], changes={'world.py': 'draft'}, request_key='old')
    assert conflict['status'] == 'conflict'
    assert use('read_workspace_draft', request_id=conflict['request_id'])['payload']['changes']['world.py'] == 'draft'
    checked = use('validate_workspace', version=version, base_revision=base)
    assert checked['status'] == 'valid' and checked['code_commit'] == commit
    assert 'main.py' in checked['source_files'] and 'world.py' in checked['source_files']
    applied = use('apply_workflow', version=version, graph_name=project['graph'],
                  bindings=checked['bindings'], base_revision=base, request_key='publish')
    assert applied['status'] == 'accepted'
    root = '/api/v1/projects/' + project['project_id']
    assert client.get(root + '/branches/work').json()['revision'] == applied['revision']
    assert '1.8 * u.kJy' in client.get(root + '/workspaces/' + ws['id'] + '/file', params={'path': 'world.py'}).json()['text']
    options = dict(version=applied['workspace_version'], request_key='launch')
    read = issue(client, project, ['read'])
    assert 'TOKEN_SCOPE' in denied(client, read, 'submit_workspace', **key, **options)
    submitted = use('submit_workspace', **options)
    assert use('submit_workspace', **options) == submitted
    assert use('list_workspace_runs')['jobs'][0]['id'] == submitted['job_id']
    assert use('get_workspace_run', job_id=submitted['job_id'])['status'] == 'QUEUED'


def test_published_data_is_available_to_the_workspace_owner_only(endpoint):
    import base64
    from aps_app.jobs.worker import run_worker
    from planner.domain import EngineProfile, PipelineDefinition

    app, client, project, token = endpoint
    call(client, token, 'fork_project', revision=project['revision'], branch_id='work', request_key='fork')
    data = call(client, token, 'propose_patch', branch_id='work', base_revision=project['revision'],
                entity={'type': 'DataProduct', 'name': 'raw', 'format_id': 'fixture', 'data': {'seconds': 17}},
                request_key='input')
    graph = PipelineDefinition(name='graph', profile=EngineProfile(name='explicit'), steps={
        'read': {'operation': 'inspect', 'obj': '@input', 'get': 'data'}}).to_dict()
    accepted = call(client, token, 'propose_patch', branch_id='work', base_revision=data['revision'],
                    entity=graph, request_key='graph')
    ws = call(client, token, 'open_workspace', branch_id='work', revision=accepted['revision'], graph_name='graph')
    key = {'workspace_id': ws['id']}
    submitted = call(client, token, 'submit_workspace', **key, version=ws['version'],
                     bindings={'input': 'raw'}, request_key='run')
    job_id = submitted['job_id']
    run_worker(app.state.store.root, once=True, job_id=job_id)
    result = complete(client, token, 'get_workspace_run', **key, job_id=job_id, result=True)
    identity = result['manifest']['provenance']['experiment_revision']
    assert identity['agent_id'] == 'protocol-test' and identity['workspace']['code_commit'] == ws['head_commit']
    run = call(client, token, 'list_script_inputs', **key)['runs'][0]
    assert run['job_id'] == job_id
    item = call(client, token, 'list_script_inputs', **key, job_id=job_id)['outputs'][0]
    chosen = {'observation': dict(job_id=job_id, step=item['step'], variant=item['variant'], revision=run['revision'])}
    inputs = call(client, token, 'read_analysis_inputs', **key, results=chosen)
    assert json.loads(base64.b64decode(inputs['observation']['bytes'])) == {'seconds': 17}
    assert len(call(client, token, 'list_workspace_runs', **key)['jobs']) == 1
    assert 'TOKEN_SCOPE' in denied(client, issue(client, project, ['read']), 'read_analysis_inputs', **key, results=chosen)
    owner = app.state.auth.resolve_user('owner')['user_id']
    app.state.auth.create_user('other', 'mcp-fixture-long-password', 'viewer')
    other = app.state.auth.resolve_user('other')['user_id']
    app.state.project_service.set_member(project['project_id'], owner, other, role='editor')
    login = client.post('/api/session/login', json={'username': 'other', 'password': 'mcp-fixture-long-password'}).json()
    client.headers['x-csrf-token'] = login['csrf_token']
    stranger = issue(client, project, ['read', 'edit'])
    assert 'WORKSPACE_NOT_FOUND' in denied(client, stranger, 'read_analysis_inputs', **key, results=chosen)
    assert 'WORKSPACE_NOT_FOUND' in denied(client, stranger, 'inspect_workspace', **key)


def test_workspace_text_replacement_keeps_unseen_pages_and_replays_the_same_edit(endpoint):
    _, client, project, token = endpoint
    call(client, token, 'fork_project', revision=project['revision'], branch_id='work', request_key='fork')
    ws = call(client, token, 'open_workspace', branch_id='work', revision=project['revision'])
    key = {'workspace_id': ws['id']}
    original = "gain = 4\n" + "# physics\n" * 2500
    saved = call(client, token, 'save_workspace_files', **key, version=ws['version'], changes={'analysis.py': original},
                 request_key='file')
    page = call(client, token, 'read_workspace_file', **key, path='analysis.py')
    assert page['truncated'] and page['code_commit'] == saved['code_commit']
    args = dict(**key, version=page['version'], path='analysis.py', code_commit=page['code_commit'], after='gain = 7')
    for before in ('', 'absent', '# physics'):
        assert 'INPUT_INVALID' in denied(client, token, 'replace_workspace_text', **args, before=before, request_key='no')
    edit = dict(**args, before='gain = 4', request_key='gain')
    response = call(client, token, 'replace_workspace_text', **edit)
    assert response['status'] == 'saved' and response['version'] == page['version'] + 1
    assert call(client, token, 'replace_workspace_text', **edit) == response
    assert complete(client, token, 'read_workspace_file', **key, path='analysis.py') == original.replace('gain = 4', 'gain = 7')
    stale = dict(edit, version=response['version'], request_key='stale')
    assert 'WORKSPACE_CONFLICT' in denied(client, token, 'replace_workspace_text', **stale)


def test_board_sketch_and_merge_share_the_editors_private_history(endpoint):
    from planner.domain import EngineProfile, PipelineDefinition
    _, client, project, token = endpoint
    call(client, token, 'fork_project', revision=project['revision'], branch_id='work', request_key='fork')
    graph = PipelineDefinition(name='case', profile=EngineProfile(name='explicit'), steps={
        'look': {'operation': 'inspect', 'obj': None, 'get': 'name'}}).to_dict()
    first = call(client, token, 'propose_patch', branch_id='work', base_revision=project['revision'],
                 entity=graph, request_key='first')
    ws = call(client, token, 'open_workspace', branch_id='work', revision=first['revision'], graph_name='case')

    def use(name, **args):
        return complete(client, token, name, workspace_id=ws['id'], **args)

    world = {'type': 'DataProduct', 'name': 'experiment', 'format_id': 'experiment-system-1.0', 'data': {
        'system_id': 'array', 'components': [], 'connections': [], 'model_bindings': [], 'mounts': []}}
    sketch = use('save_workspace_sketch', version=ws['version'], revision=first['revision'], world=world, graph=graph,
                 bindings={}, positions={'look': [55, 60]}, world_positions={}, request_key='sketch')
    assert sketch['status'] == 'saved'
    board = use('read_workspace_sketch')
    assert board['positions']['look'] == [55, 60] and board['world']['name'] == 'experiment'
    graph['steps']['look']['get'] = 'type'
    second = call(client, token, 'propose_patch', branch_id='work', base_revision=first['revision'], entity=graph,
                  source_origin='case', request_key='second')
    preview = use('preview_workspace_merge', version=board['version'], target_revision=second['revision'],
                  target_graph='case', request_key='compare')
    assert preview['status'] == 'ready'
    result = use('read_merge_file', merge_id=preview['request_id'], path='workflow.py')
    assert "'type'" in result['merged']
    merged = use('apply_workspace_merge', version=board['version'], merge_id=preview['request_id'],
                 resolutions={}, request_key='merge')
    assert merged['status'] == 'merged'
    assert use('read_workspace_sketch')['positions'] == board['positions']
