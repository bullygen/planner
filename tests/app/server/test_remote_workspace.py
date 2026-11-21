"""The installed Python client and graphical editor share immutable source and workspace receipts."""

from copy import deepcopy
import json

import httpx
import pytest

from aps_app.jobs.worker import run_worker
from planner.client import RemoteError, WorkspaceHandle

from .test_mcp import call
from .test_project_source_workspace import sources
from .test_remote_client import api, client

__all__ = ['api']


def test_python_files_graph_patch_and_merge_keep_the_same_region_and_job(api):
    app, browser, project, revision, issued, forward = api
    attempts = []
    def lose_first_file_reply(request):
        response = forward(request)
        if request.method == 'POST' and request.url.path.endswith('/files'):
            attempts.append((request.headers.get('Idempotency-Key'), request.content))
            if len(attempts) == 1:
                raise httpx.ReadError('lost file acknowledgement', request=request)
        return response

    with client(api, lose_first_file_reply) as remote:
        branch = remote.fork(revision, 'sdk', request_key='fork')
        assert remote.fork(revision, 'sdk', request_key='fork') == branch
        ws = remote.open_workspace('sdk', revision)
        assert isinstance(ws, WorkspaceHandle) and issued['token'] not in repr(ws)
        state = ws.state()
        files = sources()
        published = ws.save_files(state['version'], files | {'analysis.txt': 'Unmanaged notes\n'}, request_key='files')
        assert attempts[0] == attempts[1] and published['version'] == state['version'] + 1
        with pytest.raises(RemoteError) as stale:
            ws.save_files(state['version'], {'analysis.txt': 'unsaved attempt'}, request_key='stale')
        rejected = ws.draft(stale.value.details['response']['request_id'])
        assert rejected['status'] == 'conflict' and rejected['payload']['changes']['analysis.txt'] == 'unsaved attempt'
        assert ws.validate(published['version'], revision)['bindings'] == {'item': 'input'}
        accepted = ws.apply_workflow(published['version'], revision, 'region-graph', request_key='region')
        source = remote.workflow('sdk', 'region-graph', revision=accepted['revision'])
        assert source['files']['main.py'] == files['main.py']
        assert set(source['source_map']) == {'label', 'data'}
        comment = '# Private note from the author\n'
        private = ws.save_files(accepted['workspace_version'], {
            'main.py': comment + files['main.py'].replace("get='name'", "get='isactive'")})

        graph = deepcopy(source['entity'])
        graph['name'] = 'edited'
        graph['steps']['label']['attributes']['get'] = 'data'
        args = {'source_origin': 'region-graph', 'request_key': 'new-graph'}
        changed = remote.configure('sdk', accepted['revision'], graph, **args)
        assert changed == remote.configure('sdk', accepted['revision'], graph, **args)
        derived = remote.workflow('sdk', 'edited', revision=changed['revision'])
        assert derived['format_id'] == 'aps-project-source-2.0'
        assert 'expensive_builder_that_must_not_run' in derived['source_text']
        assert derived['source_map']['label']['source_hash'] == derived['source_hash']
        mcp = browser.post('/api/v1/tokens', json={'project_id':project, 'scopes':['read','edit'], 'audience':'aps-mcp-v1'}).json()
        replay = call(browser, mcp, 'propose_patch', branch_id='sdk', base_revision=accepted['revision'], entity=graph, **args)
        assert replay == changed
        linked = call(browser, mcp, 'read_workflow_source', branch_id='sdk', revision=changed['revision'],
                      object_name='edited', node_id='label')
        assert linked['content'] == derived['source_text'] and linked['sha256'] == derived['source_hash']
        assert linked['source_range'] == derived['source_map']['label'] and linked['bundle_hash'] == derived['bundle_hash']
        manifest_page = call(browser, mcp, 'read_workflow_source', branch_id='sdk', revision=changed['revision'],
                             object_name='edited', path='aps-project.json')
        assert json.loads(manifest_page['content']) == derived['manifest']
        assert browser.get('/api/v1/projects/' + project + '/branches/sdk/workflow',
            params={'object_name':'edited', 'revision':changed['revision']}).json() == derived
        preview = ws.preview_merge(private['version'], changed['revision'], 'edited')
        assert preview['status'] == 'conflicted'
        file = ws.merge_file(preview['request_id'], 'main.py')
        assert file['base'] == files['main.py'] and file['local'].startswith(comment) and file['incoming'] == derived['source_text']
        merged = ws.apply_merge(private['version'], preview['request_id'], {'main.py': comment + file['incoming']})
        assert merged['requires_apply']
        assert ws.read_file('analysis.txt')['text'] == 'Unmanaged notes\n'
        manifest = json.loads(ws.read_file('aps-project.json')['text'])
        manifest['sections']['program']['graph_name'] = 'resolved'
        saved = ws.save_files(merged['version'], {'aps-project.json': json.dumps(manifest)})
        accepted = ws.apply_workflow(saved['version'], changed['revision'], 'resolved')
        assert remote.workflow('sdk','resolved')['source_text'] == comment + file['incoming']
        handle = ws.submit_pipeline(accepted['workspace_version'], request_key='resolved-run')
        assert ws.submit_pipeline(accepted['workspace_version'], request_key='resolved-run').job_id == handle.job_id
    run_worker(app.state.store.root, once=True, job_id=handle.job_id)
    with client(api) as remote:
        handle = remote.job(handle.job_id)
        assert handle.status()['status'] == 'COMPLETE'
        measured = handle.read_value('/value', step='label')
        assert measured['value'] == 17 and measured['revision'] == accepted['revision']
        assert remote.revision('work')['revision'] == revision
        assert remote.workflow('sdk','region-graph')['source_text'] == files['main.py']


def test_workspace_submissions_remain_bounded_and_refuse_nested_waits(api, monkeypatch):
    _, _, _, revision, _, _ = api
    with client(api) as remote:
        ws = remote.open_workspace('work', revision, graph_name='graph')
        monkeypatch.setenv('APS_JOB_ID','running')
        with pytest.raises(RemoteError, match='REMOTE_NESTED_JOB'):
            ws.submit_pipeline(ws.state()['version'])
        with pytest.raises(RemoteError, match='REMOTE_NESTED_JOB'):
            ws.submit_script(1, 'request', environment={'id':'pool','revision':1})


def test_installed_remote_client_recovers_independent_copy_and_review(api):
    from planner.client import RemotePlanner
    _, browser, project, revision, _, forward = api
    token = browser.post('/api/v1/tokens', json={'project_id': project, 'scopes': ['read', 'edit', 'fork.project']}).json()['token']
    attempts = []
    def lose_first(request):
        answer = forward(request)
        if request.url.path.endswith('/forks'):
            attempts.append((request.headers['idempotency-key'], request.content))
            if len(attempts) == 1:
                raise httpx.ReadError('acknowledgement lost', request=request)
        return answer
    with RemotePlanner('http://testserver', project_id=project, token=token, allow_insecure=True,
                       transport=httpx.MockTransport(lose_first)) as remote:
        copy = remote.copy_project(revision, 'SDK copy', request_key='sdk-copy')
        assert attempts[0] == attempts[1] and copy['source_revision'] == revision and copy['project_id'] != project
        proposed = remote.propose('work', revision, 'Original work', request_key='proposal')
        assert proposed['source_revision'] == revision and remote.review(proposed['id'])['changed']
        assert remote.reviews()['reviews'][0]['id'] == proposed['id']
