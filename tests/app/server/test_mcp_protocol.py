"""Public contract at the HTTP boundary, independent of any chat or provider."""

import json
from concurrent.futures import ThreadPoolExecutor

from .test_mcp import endpoint, rpc

__all__ = ['endpoint']

COMMANDS = 'get_context search read write validate execute submit monitor cancel query display'.split()


def connect(client, project_id='', *rights):
    response = client.post('/api/v1/tokens/mcp', json={'agent_id': 'other', 'project_id': project_id,
                           'scopes': ['read', *rights], 'name': 'lab', 'ttl_seconds': 1800})
    assert response.status_code == 200, response.text
    return response.json()


def invoke(client, key, command, *, error=None, **args):
    response = rpc(client, key, 'tools/call', {'name': command, 'arguments': args})
    assert response.status_code == 200, response.text
    result = response.json()['result']
    body = result['structuredContent']
    assert bool(result.get('isError')) == bool(error) and body['trace_id'], result
    assert key['token'] not in response.text
    if error:
        assert body['code'][:4].isdigit() and body['code'][5:] == error, body
        assert body['message'] and type(body['retryable']) is bool and body['details']
        return body
    return body['data']


def test_one_catalogue_and_real_activity(endpoint):
    _, client, project, _ = endpoint
    views = []
    for pid in ('', project['project_id']):
        key = connect(client, pid)
        def record(key=key):
            data = client.get('/api/v1/tokens?audience=aps-mcp-v2').json()
            assert key['token'] not in json.dumps(data)
            return next(row for row in data if row['id'] == key['id'])
        assert record()['name'] == 'lab' and not record()['connected_at']
        listing = rpc(client, key, 'tools/list').json()['result']['tools']
        assert sorted(tool['name'] for tool in listing) == sorted(COMMANDS)
        assert record()['connected_at'] and not record()['context_at']
        assert 'oneOf' not in str(listing) and all(t['inputSchema']['additionalProperties'] is False for t in listing)
        views.append(listing)
        info = invoke(client, key, 'get_context')
        assert record()['context_at'] and record()['context_trace_id']
        assert 'tools' not in info and 'schema_ref' not in str(info)
        assert (info['project_id'] if pid else info['projects'][0]['project_id']) == project['project_id']
        for name in COMMANDS:
            invoke(client, key, name, error='INPUT_INVALID', unexpected=True)
        error = rpc(client, key, 'tools/call', {'name': 'fork_project', 'arguments': {}}).json()['error']
        assert error['code'] == -32602 and error['message'].endswith('_MCP_OPERATION_UNKNOWN')
        assert client.delete('/api/v1/tokens/' + key['id']).is_success
        assert rpc(client, key, 'tools/list').status_code == 401
    assert views[0] == views[1]
    assert client.post('/mcp/desktop/', json={}).status_code == 404
    assert client.post('/api/v1/tokens/desktop', json={}).status_code == 405
    assert not any('/agents/' in route.path for route in client.app.routes if hasattr(route, 'path'))


def test_discovery_does_not_grant_or_guess(endpoint):
    _, client, project, _ = endpoint
    pid = project['project_id']
    editor = connect(client, pid, 'edit', 'fork')
    reader = connect(client, pid)
    ctx = invoke(client, editor, 'get_context')
    ref = ctx['branch_ref']
    def choices(token, text):
        return invoke(client, token, 'search', ref=ref, scope='operations', query=text)['matches']
    choice = choices(editor, 'открыть IDE')[0]
    assert choice['op'] == choices(editor, 'open workspace')[0]['op'] == 'write.workspace.v1'
    assert choice['op'] not in str(choices(reader, 'открыть IDE'))
    schema = invoke(client, editor, 'read', ref=choice['schema_ref'])
    assert schema['version'] == 1 and 'revision' in schema['required']
    invoke(client, reader, 'read', ref=choice['schema_ref'], error='TOKEN_SCOPE')
    args = {'ref': ref, 'request_id': 'open', 'args': {'revision': ctx['revision']}}
    invoke(client, editor, 'write', **args, error='OPERATION_REQUIRED')
    stale = invoke(client, editor, 'write', **args, op='write.workspace.v0', error='SCHEMA_STALE')
    assert stale['details']['schema_ref'] == choice['schema_ref']
    invoke(client, reader, 'write', **args, op=choice['op'], error='TOKEN_SCOPE')
    args['args']['unknown'] = True
    invoke(client, editor, 'write', **args, op=choice['op'], error='INPUT_INVALID')
    assert not invoke(client, editor, 'get_context')['workspace_id']


def test_concurrent_replay_is_scoped_to_principal_and_payload(endpoint):
    _, client, project, _ = endpoint
    editor = connect(client, '', 'fork')
    context = invoke(client, editor, 'get_context', project_id=project['project_id'])
    args = {'ref': context['project_ref'], 'request_id': 'same', 'args': {'revision': project['revision'], 'branch_id': 'lab'},
            'op': 'write.branch.v1'}
    with ThreadPoolExecutor(2) as pool:
        a, b = list(pool.map(lambda _: invoke(client, editor, 'write', **args), range(2)))
    assert a == b and a['branch_id'] == 'lab'
    args['args']['branch_id'] = 'second'
    invoke(client, editor, 'write', **args, error='IDEMPOTENCY_CONFLICT')


def test_permission_matrix_covers_every_action(endpoint):
    app, client, project, _ = endpoint
    pid = project['project_id']
    editor = connect(client, pid, 'edit', 'run', 'fork', 'fork.project', 'docs.edit')
    reader = connect(client, pid)
    assert len(app.state.mcp_operations) == 88
    grants = {
        'docs.edit': {'write.article'},
        'run': {'submit.operation', 'submit.workspace', 'submit.script', 'execute.trial', 'write.run_state', 'cancel.job'},
        'fork': {'write.branch'}, 'fork.project': {'write.project_copy'},
        'edit': {'write.workspace', 'write.tutorial', 'write.files', 'write.workflow_apply', 'write.script', 'write.proposal',
                'write.configuration', 'write.replace', 'write.sketch', 'read.analysis_inputs', 'write.merge_preview',
                'write.merge_apply', 'write.parameters', 'write.generator', 'write.preparation_preview',
                'write.preparation_apply', 'write.input', 'write.source', 'write.schedule'},
    }
    for op in app.state.mcp_operations:
        if op == 'search.projects.v1':
            continue
        required = next((k for k, v in grants.items() if op[:-3] in v), 'read')
        ref = f'aps://projects/{pid}/schema/{op}'
        card = invoke(client, editor, 'read', ref=ref)
        assert card['op'] == op and card['permission'] == required
        from aps_app.adapters.mcp.registry import checked
        rule = app.state.mcp_operations[op]
        detail = invoke(client, editor, 'read', ref=card['details_ref'])
        assert set(detail['input']['properties']) == rule['fields'].keys()
        assert detail['output']['properties']
        example = invoke(client, editor, 'read', ref=card['example_ref'])
        args = example['arguments'].get('args', {})
        if op == 'write.replace.v1':
            args['path'] = 'main.py'
        checked(rule['fields'], args)
        if required != 'read':
            invoke(client, reader, 'read', ref=ref, error='TOKEN_SCOPE')


def test_direct_file_and_authorized_links_stay_in_the_project(endpoint):
    _, client, _, _ = endpoint
    p = client.post('/api/v1/projects', json={'example': 'S02'}).raise_for_status().json()
    key = connect(client, p['project_id'], 'edit')
    branch = invoke(client, key, 'get_context', branch_id='work')
    ws = invoke(client, key, 'write', ref=branch['branch_ref'], op='write.workspace.v1', request_id='open',
              args={'revision': branch['revision']})
    ctx = invoke(client, key, 'get_context', branch_id='work')
    file = invoke(client, key, 'read', ref=ctx['files']['world.py'], limit=70)
    assert file['path'] == 'world.py' and file['code_commit'] == ws['head_commit']
    link = invoke(client, key, 'display', ref=file['ref'], args={'view': 'ide'})
    assert link['url'].startswith('http://testserver/workbench/#') and ws['id'] in link['url'] and 'world.py' in link['url']
    assert not link['switched']
    assert 'view=graph' in invoke(client, key, 'display', ref=ctx['branch_ref'], args={'view': 'graph'})['url']
    invoke(client, key, 'display', ref='https://example.org/', args={'view': 'graph'}, error='MCP_REFERENCE_INVALID')
    invoke(client, key, 'read', ref=branch['branch_ref'], op='read.not_real.v1', error='MCP_OPERATION_UNKNOWN')
    over = rpc(client, key, 'tools/call', {'name': 'write', 'arguments': {'args': {'content': 'a' * (1024**2)}}})
    assert over.status_code == 413 and over.json()['code'].endswith('_MCP_REQUEST_LIMIT')
    invoke(client, key, 'display', ref='aps://projects/other', args={'view': 'queue'}, error='TOKEN_SCOPE')
    proposed = {'before': '1000.0 * u.Jy', 'after': '1.8 * u.kJy', 'version': file['version'], 'code_commit': file['code_commit'], 'sha256': '0' * 64}
    invoke(client, key, 'write', ref=file['ref'], args=proposed, request_id='replace', error='REVISION_CONFLICT')
    assert invoke(client, key, 'read', ref=file['ref'], limit=70) == file


def test_account_discovery_and_typed_examples(endpoint):
    _, client, p, _ = endpoint
    account = connect(client, '', 'edit')
    match = invoke(client, account, 'search', scope='operations', query='find projects')['matches'][0]
    assert match['op'] == 'search.projects.v1'
    schema = invoke(client, account, 'read', ref=match['schema_ref'])
    assert schema['ref'] == 'account'
    example = invoke(client, account, 'read', ref=schema['example_ref'])
    assert example['arguments']['op'] == match['op']
    assert invoke(client, account, example['command'], **example['arguments'])['projects'][0]['project_id'] == p['project_id']
    actual = invoke(client, account, 'read', ref=schema['details_ref'])
    assert actual['input']['additionalProperties'] is False
    assert actual['output']['properties']['projects']['type'] == 'array'
    invoke(client, account, 'read', ref='aps://account/schema/write.workspace.v1', error='MCP_PROJECT_REQUIRED')


def test_migration_preserves_data_and_never_activates_old_credentials(tmp_path):
    from aps_app.db import schema
    from aps_app.db.database import Database
    from sqlalchemy import inspect
    db = Database.sqlite(tmp_path / 'aps.sqlite')
    with db.transaction(write=True) as conn:
        assert 'agent_chats' not in inspect(conn).get_table_names()
        for table in (schema.mcp_requests, schema.mcp_connections):
            table.drop(conn)
        conn.exec_driver_sql('CREATE TABLE agent_chats (id TEXT)')
        conn.exec_driver_sql("INSERT INTO agent_chats VALUES ('existing')")
        conn.execute(schema.version.update().values(version_num='0025_session_projects'))
        conn.exec_driver_sql("UPDATE installation_settings SET value='saved' WHERE name='resource-policy'")
    db.migrate()
    db.migrate()
    with db.transaction() as conn:
        assert conn.exec_driver_sql('SELECT id FROM agent_chats').scalar_one() == 'existing'
        assert conn.exec_driver_sql('SELECT value FROM installation_settings').scalar_one() == 'saved'
        assert conn.exec_driver_sql('SELECT count(*) FROM mcp_connections').scalar_one() == 0
    db.close()


def test_reassemble_json_and_affected_file(endpoint):
    _, client, p, key = endpoint
    ctx = invoke(client, key, 'get_context')
    ws = invoke(client, key, 'write', ref=ctx['branch_ref'], op='write.workspace.v1', request_id='open',
              args={'revision': ctx['revision']})
    path = 'test.py'
    result = invoke(client, key, 'write', ref=ws['workspace_ref'], op='write.files.v1', request_id='save',
                  args={'version': ws['version'], 'changes': {path: '# наблюдения 🪐'}})
    file = invoke(client, key, 'read', ref=result['affected'][0])
    assert file['path'] == path and file['sha256'] == result['diff']['files'][path]
    options = {'ref': ws['workspace_ref'], 'limit': 80}
    chunks = []
    for _ in range(100):
        row = rpc(client, key, 'tools/call', {'name': 'read', 'arguments': options}).json()['result']['structuredContent']
        chunks.append(row['data']['content'])
        if not row.get('truncated'):
            break
        assert row['next_cursor'] != options.get('cursor')
        options['cursor'] = row['next_cursor']
    assert json.loads(''.join(chunks))['version'] == result['version']
    refused = invoke(client, key, 'write', ref=ws['workspace_ref'], op='write.files.v1', request_id='delete',
                   args={'version': result['version'], 'changes': {path: None}}, error='MCP_CONFIRMATION_REQUIRED')
    link = invoke(client, key, 'display', ref=file['ref'], args={'view': 'ide'})['url']
    assert refused['details']['url'] == link and result['code_commit'] in link and path in link
    invoke(client, key, 'display', ref=file['ref'], args={'view': 'ide', 'revision': 'stale'}, error='INPUT_INVALID')
    assert invoke(client, key, 'read', ref=file['ref']) == file
    invoke(client, key, 'display', ref=file['ref'], args={'view': 'queue'}, error='INPUT_INVALID')
    invoke(client, key, 'display', ref=file['ref'], args={'view': 'ide', 'path': 'other.py'}, error='INPUT_INVALID')


def test_syntax_diagnostic_identifies_the_unmodified_private_source(endpoint):
    _, client, p, key = endpoint
    ctx = invoke(client, key, 'get_context')
    ws = invoke(client, key, 'write', ref=ctx['branch_ref'], op='write.workspace.v1', request_id='open',
              args={'revision': ctx['revision']})
    text = '# observation\ndef run_experiment(:\n'
    saved = invoke(client, key, 'write', ref=ws['workspace_ref'], op='write.files.v1', request_id='edit',
                 args={'version': ws['version'], 'changes': {'main.py': text}})
    response = invoke(client, key, 'validate', ref=ws['workspace_ref'], error='SOURCE_SYNTAX',
                    args={'version': saved['version'], 'base_revision': ctx['revision']})
    report = response['details']
    assert report['file'] == 'main.py' and report['line'] >= 2 and report['column'] > 0 and report['severity'] == 'error'
    assert report['code'] == response['code'] and report['actual'] and report['expected']
    assert invoke(client, key, 'read', ref=saved['affected'][0])['content'] == text
    assert invoke(client, key, 'get_context')['revision'] == p['revision']
