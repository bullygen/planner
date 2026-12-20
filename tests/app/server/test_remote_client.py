"""The installed-library HTTP client drives the same queue as browser sessions."""

import json
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
import uvicorn
from aps_app.adapters.web.api import create_app
from aps_app.jobs.worker import run_worker
from fastapi.testclient import TestClient

from planner.client import RemoteError, RemotePlanner
from planner.domain import DataProduct, PipelineDefinition


@pytest.fixture
def api(tmp_path):
    app = create_app(tmp_path, allow_insecure_lan=True, allowed_hosts=['testserver', '127.0.0.1'])
    app.state.auth.create_user('owner', 'remote-client-test-password', 'admin')
    with TestClient(app) as owner, TestClient(app) as bearer:
        login = owner.post('/api/session/login', json={'username': 'owner', 'password': 'remote-client-test-password'})
        owner.headers['x-csrf-token'] = login.json()['csrf_token']
        created = owner.post('/api/v1/projects', json={}).json()
        project = created['project_id']
        url = '/api/v1/projects/' + project
        owner.post(url + '/branches', json={'revision': created['revision'], 'branch_id': 'work'}).raise_for_status()
        revision = created['revision']
        for entity in (DataProduct(name='input', format_id='fixture', data={'value': 17}),
                PipelineDefinition(name='graph', steps={'read': {'operation': 'inspect', 'obj': '@input', 'get': 'data'}})):
            answer = owner.post(url + '/branches/work/configure', json={'base_revision': revision, 'entity': entity.to_dict()})
            answer.raise_for_status()
            revision = answer.json()['revision']
        issued = owner.post('/api/v1/tokens', json={'project_id': project, 'scopes': ['read', 'run', 'edit', 'fork']}).json()
        def forward(request):
            result = bearer.request(request.method, request.url.raw_path.decode(), content=request.content, headers=dict(request.headers))
            return httpx.Response(result.status_code, headers=result.headers, content=result.content)
        yield app, owner, project, revision, issued, forward


def client(api, handler=None):
    _, _, project, _, issued, forward = api
    return RemotePlanner('http://testserver', project_id=project, token=issued['token'], allow_insecure=True,
                         transport=httpx.MockTransport(handler or forward))


def test_log_reader_preserves_utf8_across_page_boundaries():
    import base64
    import codecs
    from planner.client import JobHandle

    raw = 'Я'.encode()
    def logs(request):
        offset = int(request.url.params['offset'])
        return httpx.Response(200, json={'offset': offset, 'next_offset': offset + 1,
            'data_base64': base64.b64encode(raw[offset:offset+1]).decode(), 'size_bytes': len(raw),
            'available': True, 'at_end': offset + 1 == len(raw), 'terminal': True})

    with RemotePlanner('https://aps.example.org', project_id='project', token='test',
                       transport=httpx.MockTransport(logs)) as remote:
        handle = JobHandle(remote, 'job', 'expected')
        decoder = codecs.getincrementaldecoder('utf-8')()
        first = handle.logs(limit=1)
        assert decoder.decode(first.data, final=first.at_end and first.terminal) == ''
        last = handle.logs(offset=first.next_offset, limit=1)
        assert decoder.decode(last.data, final=last.at_end and last.terminal) == 'Я'


def test_status_limits_poll_time_and_checks_revision(monkeypatch):
    from types import SimpleNamespace

    from planner.client import JobHandle

    def poll(request):
        if request.extensions['timeout']['read'] == 1.:
            raise httpx.ReadTimeout('no response')
        assert request.extensions['timeout']['read'] == .125
        return httpx.Response(200, json={'id': 'job', 'revision': 'other'})

    with RemotePlanner('https://aps.example.org', project_id='project', token='test',
                       transport=httpx.MockTransport(poll)) as remote:
        handle = JobHandle(remote, 'job', 'expected')
        with pytest.raises(RemoteError, match='REMOTE_REVISION_MISMATCH'):
            handle.status(timeout=.125)
        with pytest.raises(RemoteError, match='REMOTE_INPUT_INVALID'):
            handle.status(timeout=float('nan'))
        times = iter((0., 2., 0., 0., 2.))
        monkeypatch.setattr('planner.client.remote.time', SimpleNamespace(monotonic=lambda: next(times)))
        with pytest.raises(TimeoutError, match='^1925_REMOTE_JOB_WAIT_TIMEOUT:'):
            handle.wait(timeout=1.)
        with pytest.raises(TimeoutError, match='^1924_REMOTE_JOB_POLL_TIMEOUT:'):
            handle.wait(timeout=1.)


def test_sdk_recovers_accepted_submit_controls_job_and_reads_worker_result(api):
    app, _, project, revision, issued, forward = api
    attempts = []
    def lose_reply(request):
        response = forward(request)
        if request.method == 'POST' and request.url.path.endswith('/jobs'):
            attempts.append(request.headers['Idempotency-Key'])
            if len(attempts) == 1:
                raise httpx.ReadError('acknowledgement lost', request=request)
        return response
    with client(api, lose_reply) as remote:
        handle = remote.submit_pipeline('work', revision, 'graph', bindings={'input': 'input'}, request_key='recover')
        assert attempts == ['recover', 'recover']
        assert len(app.state.jobs.list(project)) == 1
        assert remote.recover_submission('recover').job_id == handle.job_id
        assert issued['token'] not in repr(handle) + repr(remote) + str(handle.to_dict())
        assert handle.control('pause', request_key='pause-once')['phase'] == 'PAUSED'
        assert handle.command_receipt('pause-once')['phase'] == 'PAUSED'
        assert handle.wait(timeout=.1)['status'] == 'PAUSED'
        assert handle.logs().available is False
        with pytest.raises(RemoteError, match='JOB_VERSION_CONFLICT'):
            handle.control('cancel', expected_version=0, request_key='stale')
        handle.control('resume')
        with pytest.raises(TimeoutError):
            handle.wait(timeout=.03, poll_interval=.01)
        assert handle.status()['status'] == 'QUEUED'
        run_worker(app.state.store.root, once=True, job_id=handle.job_id)
        assert handle.wait(timeout=2)['status'] == 'COMPLETE'
        assert handle.result_ref.revision == revision
        assert handle.result_ref.project_id == project
        assert handle.result()['result']['data']['steps']['read']['output']['value'] == {'value': 17}
        assert handle.logs().data and handle.logs().terminal
        events = remote.events()['events']
        assert [row['payload']['status'] for row in events if row['run_id'] == handle.job_id] == [
            'QUEUED', 'PAUSED', 'QUEUED', 'RUNNING', 'COMPLETE']


def test_sdk_reports_uncertain_transport_and_rejects_nested_queue_or_redirect(api, monkeypatch):
    _, _, _, revision, issued, _ = api
    attempts = []
    def disconnected(request):
        attempts.append(request.headers.get('Idempotency-Key'))
        raise httpx.ConnectError('offline', request=request)
    with client(api, disconnected) as remote:
        with pytest.raises(RemoteError) as failure:
            remote.submit_pipeline('work', revision, 'graph', request_key='same-key')
        assert failure.value.code == '1008_REMOTE_UNAVAILABLE'
        assert failure.value.details['request_key'] == 'same-key'
        assert attempts == ['same-key', 'same-key']
        monkeypatch.setenv('MISSION_PLANNER_JOB_MARKER', 'bounded-job')
        with pytest.raises(RemoteError, match='REMOTE_NESTED_JOB'):
            remote.submit_pipeline('work', revision, 'graph')
        assert len(attempts) == 2
    called = []
    def redirect(request):
        called.append(str(request.url))
        return httpx.Response(302, headers={'Location': 'https://unrelated.invalid'}, json={})
    with client(api, redirect) as remote, pytest.raises(RemoteError, match='REMOTE_HTTP_ERROR'):
        remote.revision()
    assert len(called) == 1 and 'unrelated.invalid' not in called[0]
    assert issued['token'] not in str(failure.value)

    with client(api, lambda _: httpx.Response(200, json={'id': 'other', 'revision': revision})) as remote:
        with pytest.raises(RemoteError, match='REMOTE_REVISION_MISMATCH'):
            remote.job('requested')
    with client(api, lambda _: httpx.Response(200, json={'project_id': api[2], 'branch_id': 'work'})) as remote:
        with pytest.raises(RemoteError, match='REMOTE_RESPONSE_INVALID'):
            remote.open_workspace('work', revision)


def test_receipts_recover_after_all_mutation_replies_are_lost(api):
    app, _, project, revision, _, forward = api
    attributes = {'bindings': {'input': 'input'}}
    received = []
    def lose(request):
        response = forward(request)
        if request.method == 'POST':
            assert response.status_code == 200
            received.append(json.loads(request.content))
            attributes['bindings']['input'] = 'changed-after-send'
            raise httpx.ReadError('lost response', request=request)
        return response
    with client(api, lose) as remote:
        with pytest.raises(RemoteError, match='REMOTE_UNAVAILABLE'):
            remote.submit('work', revision, 'run_pipeline', 'graph', attributes=attributes, request_key='lost')
        assert received[0] == received[1] and received[0]['attributes']['bindings']['input'] == 'input'
        handle = remote.recover_submission('lost')
        assert len(app.state.jobs.list(project)) == 1
        with pytest.raises(RemoteError) as failed:
            handle.control('pause', request_key='lost-control')
        assert failed.value.details['expected_version'] == 0
        assert handle.command_receipt('lost-control')['status'] == 'PAUSED'
        assert handle.status()['version'] == 1


def test_sdk_uses_actual_loopback_http_and_preserves_new_intent(api):
    app, owner, project, revision, _, _ = api
    operator_id = app.state.auth.create_user('operator', 'remote-operator-password', 'viewer')
    owner_id = app.state.auth.resolve_user('owner')['user_id']
    app.state.project_service.set_member(project, owner_id, operator_id, role='operator')
    with TestClient(app) as browser:
        login = browser.post('/api/session/login', json={'username': 'operator', 'password': 'remote-operator-password'})
        browser.headers['x-csrf-token'] = login.json()['csrf_token']
        issued = browser.post('/api/v1/tokens', json={'project_id': project, 'scopes': ['read', 'run']}).json()
    listener = socket.socket()
    listener.bind(('127.0.0.1', 0))
    server = uvicorn.Server(uvicorn.Config(app, log_level='error', access_log=False))
    thread = threading.Thread(target=server.run, kwargs={'sockets': [listener]}, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 5
        while not server.started and thread.is_alive() and time.monotonic() < deadline:
            time.sleep(.01)
        assert server.started
        url = 'http://127.0.0.1:' + str(listener.getsockname()[1])
        with RemotePlanner(url, project_id=project, token=issued['token'], allow_insecure=True) as remote:
            start = threading.Barrier(2)
            def python_submit():
                start.wait(timeout=5)
                return remote.submit_pipeline('work', revision, 'graph', bindings={'input': 'input'})
            def browser_submit():
                start.wait(timeout=5)
                response = owner.post('/api/v1/projects/' + project + '/branches/work/jobs',
                    headers={'Idempotency-Key': 'browser-concurrent'}, json={'revision': revision,
                        'operation': 'run_pipeline', 'object_name': 'graph', 'attributes': {'bindings': {'input': 'input'}}})
                response.raise_for_status()
                return response.json()['job_id']
            with ThreadPoolExecutor(max_workers=2) as pool:
                python_job, browser_job = pool.submit(python_submit), pool.submit(browser_submit)
                first, second_id = python_job.result(timeout=10), browser_job.result(timeout=10)
            second = remote.job(second_id)
            assert first.job_id != second.job_id
            assert app.state.jobs.get(first.job_id)['owner'] == operator_id
            assert app.state.jobs.get(second.job_id)['owner'] == owner_id
            with pytest.raises(RemoteError, match='PROJECT_FORBIDDEN'):
                second.control('cancel')
            assert first.control('cancel')['status'] == 'CANCELLED'
            assert second.status()['status'] == 'QUEUED'
            assert remote.job(first.job_id).wait(timeout=1)['status'] == 'CANCELLED'
    finally:
        server.should_exit = True
        thread.join(timeout=5)
        listener.close()
        assert not thread.is_alive()


def test_sse_resumes_cursor_and_rechecks_revoked_credentials(api, monkeypatch):
    app, owner, project, _, issued, _ = api
    seen = threading.Event()
    original = app.state.project_service.events
    def read(*args, **kwargs):
        result = original(*args, **kwargs)
        seen.set()
        return result
    monkeypatch.setattr(app.state.project_service, 'events', read)
    url = '/api/v1/projects/' + project + '/events/stream'
    def listen():
        with TestClient(app) as reader:
            return reader.get(url, headers={'Authorization': 'Bearer ' + issued['token'], 'Last-Event-ID': '1'})
    with ThreadPoolExecutor(max_workers=1) as pool:
        response = pool.submit(listen)
        assert seen.wait(5)
        owner.delete('/api/v1/tokens/' + issued['id']).raise_for_status()
        result = response.result(timeout=5)
    assert result.status_code == 200 and result.headers['content-type'].startswith('text/event-stream')
    assert 'event: access.revoked' in result.text and 'event: branch.created' in result.text
    assert 'event: project.created' not in result.text
    assert issued['token'] not in result.text
    assert owner.get(url, headers={'Last-Event-ID': 'invalid'}).status_code == 409


def test_sdk_preserves_explicit_trainer_route(monkeypatch):
    seen=[]
    remote=object.__new__(RemotePlanner)
    monkeypatch.setattr(remote,'submit',lambda branch,revision,operation,name,**options:seen.append(operation))
    remote.submit_pipeline('work','r1','workbench')
    remote.submit_pipeline('work','r1','workbench',execution_kind='trainer')
    assert seen==['run_pipeline','run_training_pipeline']
    with pytest.raises(RemoteError, match='REMOTE_INPUT_INVALID'):
        remote.submit_pipeline('work','r1','workbench',execution_kind='other')
