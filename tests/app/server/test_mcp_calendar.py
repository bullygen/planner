"""MCP and the operator inspect and revise the same published schedule."""

import json

from aps_app.jobs.worker import run_worker
from tests.fixtures.antenna import demo_intent
from .test_mcp import call, endpoint, rpc


def test_calendar_tools(endpoint):
    _, client, _, token = endpoint
    names = {t['name']: t['annotations']['readOnlyHint'] for t in rpc(client, token, 'tools/list').json()['result']['tools']}
    assert {'schedule_slots', 'control_run'} <= names.keys()
    for name in ('list_runs', 'training_results', 'run_context', 'read_run_log', 'run_receipt',
                 'read_schedule_view', 'schedule_slots', 'preview_schedule', 'export_schedule'):
        assert names[name]
    assert not names['control_run'] and not names['save_schedule']


def test_control_preview_publish_and_permissions(endpoint):
    app, client, project, token = endpoint
    root = '/api/v1/projects/' + project['project_id']
    reader = client.post('/api/v1/tokens', json={'project_id': project['project_id'],
        'scopes': ['read'], 'audience': 'aps-mcp-v1'}).raise_for_status().json()
    branch = 'work'
    call(client, token, 'fork_project', revision=project['revision'], branch_id=branch, request_key='fork')
    intent = demo_intent(scan_count=2)
    revision = call(client, token, 'propose_patch', branch_id=branch, base_revision=project['revision'],
                    entity=intent.to_dict(), request_key='intent')['revision']
    job = call(client, token, 'submit_run', branch_id=branch, revision=revision, operation='schedule',
               object_name=intent.name, attributes={}, request_key='plan')['job_id']
    work = root + '/branches/' + branch
    url = root + '/jobs/' + job

    def denied(name, arguments):
        error = rpc(client, reader, 'tools/call', {'name': name, 'arguments': arguments}).json()['result']
        assert error['isError'] and 'TOKEN_SCOPE' in json.dumps(error)

    assert call(client, reader, 'list_runs', branch_id=branch) == client.get(work + '/runs').raise_for_status().json()
    assert call(client, reader, 'run_receipt', key='plan')['job_id'] == job
    assert call(client, reader, 'run_context', job_id=job) == client.get(url + '/context').raise_for_status().json()
    pause = dict(job_id=job, action='pause', expected_version=0, request_key='pause')
    denied('control_run', pause)
    paused = call(client, token, 'control_run', **pause)
    assert paused['status'] == 'PAUSED'
    assert call(client, reader, 'run_receipt', job_id=job, key='pause')['version'] == paused['version']
    call(client, token, 'control_run', job_id=job, action='resume', expected_version=paused['version'], request_key='resume')
    assert call(client, token, 'control_run', **pause) == paused | {'reused': True}
    stale = rpc(client, token, 'tools/call', {'name':'control_run', 'arguments':pause | {'request_key':'stale'}}).json()['result']
    assert stale['isError'] and 'JOB_VERSION_CONFLICT' in json.dumps(stale)
    run_worker(app.state.store.root, once=True, job_id=job)
    state = call(client, reader, 'get_run', job_id=job)
    assert state['status'] == 'COMPLETE', state
    page = call(client, reader, 'run_context', job_id=job, limit=30)
    more = call(client, reader, 'run_context', job_id=job, limit=30, offset=page['next_offset'])
    assert page['truncated'] and page['sha256'] == more['sha256'] and more['offset'] == 30
    assert call(client, reader, 'read_run_log', job_id=job) == client.get(url+'/logs').raise_for_status().json()
    assert call(client, reader, 'training_results', branch_id=branch, revision=revision, graph='x', step='training')['results'] == []
    calendar = url + '/calendar'
    output = call(client, reader, 'get_run', job_id=job, calendar='outputs')['outputs'][0]
    source = dict(step=output.get('step'), variant=output.get('variant'))
    first = call(client, reader, 'get_run', job_id=job, calendar='window', **source)['actions'][0]
    assert call(client, reader, 'schedule_slots', job_id=job, branch=branch, **source) == (
        client.get(calendar + '/slots', params={'branch':branch}).raise_for_status().json())
    for view in ('solver', 'series'):
        assert call(client, reader, 'read_schedule_view', job_id=job, view=view, **source) == (
            client.get(calendar + '/' + view).raise_for_status().json())
    for view in ('map', 'orbit'):
        assert call(client, reader, 'read_schedule_view', job_id=job, view=view, time_s=30., **source) == (
            client.get(calendar + '/spatial', params={'layer': view, 'time_s':30}).raise_for_status().json())
    proposal = dict(branch=branch, action_id=first['id'], changes=[], **source)
    assert call(client, reader, 'preview_schedule', job_id=job, **proposal) == (
        client.post(calendar + '/preview', json=proposal).raise_for_status().json())
    draft = dict(branch=branch, changes=[dict(action_id=first['id'], patch={'locked':True})], **source)
    exported = call(client, reader, 'export_schedule', job_id=job, **draft)
    assert exported == client.post(calendar + '/file', json=draft).raise_for_status().json()
    args = dict(job_id=job, branch=branch, base_revision=revision, content=exported['content'],
                name='imported', request_key='save', **source)
    denied('save_schedule', args)
    assert client.get(work).json()['revision'] == revision
    accepted = call(client, token, 'save_schedule', **args)
    assert accepted['status'] == 'accepted' and accepted['revision'] != revision
    assert call(client, token, 'save_schedule', **args)['revision'] == accepted['revision']
    assert client.get(work).json()['project']['items']['imported']['status'] == 'DRAFT'
