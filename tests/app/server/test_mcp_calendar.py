"""MCP and the operator inspect and revise the same published schedule."""

import json

from aps_app.jobs.worker import run_worker

from tests.fixtures.antenna import demo_intent

from .test_mcp import call, endpoint, request

__all__ = ['endpoint']


def test_control_preview_publish_and_permissions(endpoint):
    app, client, project, token = endpoint
    root = '/api/v1/projects/' + project['project_id']
    reader = client.post('/api/v1/tokens/mcp', json={'project_id': project['project_id'],
        'scopes': ['read'], 'agent_id': 'other'}).raise_for_status().json()
    branch = 'work'
    call(client, token, 'write.branch', revision=project['revision'], branch_id=branch, request_key='fork')
    intent = demo_intent(scan_count=2)
    revision = call(client, token, 'write.configuration', branch_id=branch, base_revision=project['revision'],
                    entity=intent.to_dict(), request_key='intent')['revision']
    job = call(client, token, 'submit.operation', branch_id=branch, revision=revision, operation='schedule',
               object_name=intent.name, attributes={}, request_key='plan')['job_id']
    work = root + '/branches/' + branch
    url = root + '/jobs/' + job

    def denied(name, arguments):
        error = request(client, reader, name, **arguments)
        assert error['isError'] and 'TOKEN_SCOPE' in json.dumps(error)

    runs = call(client, reader, 'monitor.jobs', branch_id=branch)['runs']
    assert [row['id'] for row in runs] == [row['id'] for row in client.get(work + '/runs').json()['runs']]
    assert call(client, reader, 'monitor.receipt', key='plan')['job_id'] == job
    assert call(client, reader, 'monitor.run_context', job_id=job) == client.get(url + '/context').raise_for_status().json()
    pause = dict(job_id=job, action='pause', expected_version=0, request_key='pause')
    denied('write.run_state', pause)
    paused = call(client, token, 'write.run_state', **pause)
    assert paused['status'] == 'PAUSED'
    assert call(client, reader, 'monitor.receipt', job_id=job, key='pause')['version'] == paused['version']
    call(client, token, 'write.run_state', job_id=job, action='resume', expected_version=paused['version'], request_key='resume')
    assert call(client, token, 'write.run_state', **pause) == paused
    stale = request(client, token, 'write.run_state', **pause | {'request_key': 'stale'})
    assert stale['isError'] and 'JOB_VERSION_CONFLICT' in json.dumps(stale)
    run_worker(app.state.store.root, once=True, job_id=job)
    state = call(client, reader, 'monitor.job', job_id=job)
    assert state['status'] == 'COMPLETE', state
    page = call(client, reader, 'monitor.run_context', job_id=job, limit=30)
    more = call(client, reader, 'monitor.run_context', job_id=job, limit=30, offset=page['next_offset'])
    assert page['truncated'] and page['sha256'] == more['sha256'] and more['offset'] == 30
    assert call(client, reader, 'monitor.log', job_id=job) == client.get(url + '/logs').raise_for_status().json()
    assert call(client, reader, 'query.training', branch_id=branch, revision=revision, graph='x', step='training')['results'] == []
    calendar = url + '/calendar'
    output = call(client, reader, 'monitor.job', job_id=job, calendar='outputs')['outputs'][0]
    source = dict(step=output.get('step'), variant=output.get('variant'))
    first = call(client, reader, 'monitor.job', job_id=job, calendar='window', **source)['actions'][0]
    assert call(client, reader, 'query.slots', job_id=job, branch=branch, **source) == (
        client.get(calendar + '/slots', params={'branch': branch}).raise_for_status().json())
    for view in ('solver', 'series'):
        assert call(client, reader, 'query.schedule_view', job_id=job, view=view, **source) == (
            client.get(calendar + '/' + view).raise_for_status().json())
    for view in ('map', 'orbit'):
        assert call(client, reader, 'query.schedule_view', job_id=job, view=view, time_s=30., **source) == (
            client.get(calendar + '/spatial', params={'layer': view, 'time_s': 30}).raise_for_status().json())
    proposal = dict(branch=branch, action_id=first['id'], changes=[], **source)
    assert call(client, reader, 'query.schedule_preview', job_id=job, **proposal) == (
        client.post(calendar + '/preview', json=proposal).raise_for_status().json())
    draft = dict(branch=branch, changes=[dict(action_id=first['id'], patch={'locked': True})], **source)
    exported = call(client, reader, 'query.schedule_export', job_id=job, **draft)
    assert exported == client.post(calendar + '/file', json=draft).raise_for_status().json()
    args = dict(job_id=job, branch=branch, base_revision=revision, content=exported['content'],
                name='imported', request_key='save', **source)
    denied('write.schedule', args)
    assert client.get(work).json()['revision'] == revision
    accepted = call(client, token, 'write.schedule', **args)
    assert accepted['status'] == 'accepted' and accepted['revision'] != revision
    assert call(client, token, 'write.schedule', **args)['revision'] == accepted['revision']
    assert client.get(work).json()['project']['items']['imported']['status'] == 'DRAFT'
