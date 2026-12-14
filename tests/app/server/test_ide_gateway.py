"""Real HTTP/WS over Unix sockets; the editor remains outside the APS origin."""

import asyncio
import json
import os
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import Mock

import httpx
import pytest
import uvicorn
from aps_app.workspaces.gateway import WorkspaceGateway
from aps_app.workspaces.runtime import WorkspaceRuntimeRegistry
from aps_app.workspaces.service import Workspaces
from fastapi import FastAPI, Request, WebSocket
from fastapi.responses import Response
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from planner.errors import PlannerError
from planner.storage.local_project_store import atomic_json

from .test_auth_store import auth
from .test_ide_access import context

__all__ = ['auth']


@pytest.fixture
def gateway(auth, tmp_path):
    store, clock, actor, login, principal, projects, fields = context(auth)
    records = tmp_path / 'routes'; records.mkdir(mode=0o700)
    with tempfile.TemporaryDirectory(prefix='aps-uds-') as temporary:
        sockets = Path(temporary)
        directory = sockets / fields['workspace_id'] / '1'; directory.mkdir(parents=True)
        socket = directory / 'ide.sock'
        record = {'format_id': 'aps-workspace-runtime-1.0', 'project_id': fields['project_id'],
            'workspace_id': fields['workspace_id'], 'user_id': actor, 'generation': 1,
            'expires': clock[0] + 3600, 'state': 'READY', 'attestation': None}
        atomic_json(records / (fields['workspace_id'] + '.json'), record)
        registry = WorkspaceRuntimeRegistry(records, sockets, parent_origin='http://aps.localhost',
            origin_template='http://{workspace_id}.aps.localhost', clock=lambda: clock[0], trusted_fixture=True)
        service = Workspaces(projects)
        app = WorkspaceGateway(service, store, registry)
        upstream = FastAPI()
        @upstream.get('/healthz')
        def health():
            return {'status': 'alive'}
        @upstream.api_route('/echo', methods=['GET', 'POST'])
        async def echo(request: Request):
            return {'cookie': request.headers.get('cookie'), 'authorization': request.headers.get('authorization'),
                    'csrf': request.headers.get('x-csrf-token'), 'host': request.headers.get('host'),
                    'body': (await request.body()).decode()}
        @upstream.get('/headers')
        def headers():
            return Response('private', headers={'Set-Cookie': 'planner_session=not-forwarded',
                'X-Frame-Options': 'DENY', 'Content-Security-Policy': "default-src 'self'; frame-ancestors 'self'"})
        @upstream.get('/redirect')
        def redirect():
            return Response(status_code=302, headers={'Location': 'http://untrusted.invalid/private'})
        @upstream.websocket('/socket')
        async def websocket(websocket: WebSocket):
            await websocket.accept()
            await websocket.send_json({'cookie': websocket.headers.get('cookie'), 'authorization': websocket.headers.get('authorization')})
            try:
                while True:
                    value = await websocket.receive()
                    if value['type'] == 'websocket.disconnect': break
                    if value.get('bytes') is not None: await websocket.send_bytes(value['bytes'])
                    else: await websocket.send_text(value.get('text', ''))
            except WebSocketDisconnect:
                pass
        server = uvicorn.Server(uvicorn.Config(upstream, uds=str(socket), log_level='error', lifespan='off'))
        thread = threading.Thread(target=server.run)
        thread.start()
        try:
            for _ in range(200):
                if server.started: break
                time.sleep(.01)
            assert server.started
            endpoint = registry.resolve(fields['workspace_id'])
            with TestClient(app, base_url=endpoint.origin) as client:
                yield app, client, store, login, principal, fields, record, registry, endpoint
        finally:
            server.should_exit = True
            thread.join(timeout=5)
            assert not thread.is_alive()


def connect(rig):
    app, client, store, _, principal, fields, _, registry, _ = rig
    opened = asyncio.run(app.open(fields['project_id'], fields['workspace_id'], principal))
    response = client.post('/_aps/bootstrap', headers={'Origin': registry.parent_origin}, json={'ticket': opened['ticket']})
    assert response.status_code == 204, response.text
    assert 'httponly' in response.headers['set-cookie'].lower()
    return opened


def test_handoff_http_and_header_boundary(gateway):
    app, client, _, _, _, _, _, registry, endpoint = gateway
    assert client.get('/echo').status_code == 401
    assert client.post('/_aps/bootstrap', headers={'Origin': 'http://evil.localhost'}, json={'ticket': 'bad'}).status_code == 403
    opened = connect(gateway)
    assert opened['isolation'] == 'TRUSTED_LOCAL_FIXTURE'
    value = client.get('/echo', headers={'Authorization': 'Bearer never-forward', 'X-CSRF-Token': 'never-forward'}).json()
    assert value['cookie'] is None and value['authorization'] is None and value['csrf'] is None
    assert value['host'] == urlsplit_host(endpoint.origin)
    assert client.post('/echo', content='owned', headers={'Origin': endpoint.origin}).json()['body'] == 'owned'
    assert client.post('/echo', content='foreign', headers={'Origin': registry.parent_origin}).status_code == 403
    answer = client.get('/headers')
    assert 'set-cookie' not in answer.headers and 'x-frame-options' not in answer.headers
    assert "frame-ancestors 'self' " + registry.parent_origin in answer.headers['content-security-policy']
    assert answer.headers['cache-control'] == 'no-store'
    assert client.get('/redirect').json()['code'] == '1657_WORKSPACE_REDIRECT_FORBIDDEN'
    assert client.post('/_aps/bootstrap', headers={'Origin': registry.parent_origin}, json={'ticket': opened['ticket']}).status_code == 401


def urlsplit_host(value):
    from urllib.parse import urlsplit
    return urlsplit(value).netloc


def test_websocket_binary_text_and_live_logout_revocation(gateway):
    _, client, store, login, _, _, _, _, endpoint = gateway
    connect(gateway)
    with client.websocket_connect(endpoint.origin.replace('http://', 'ws://') + '/socket', headers={'Origin': endpoint.origin}) as websocket:
        assert websocket.receive_json() == {'cookie': None, 'authorization': None}
        websocket.send_text('text'); assert websocket.receive_text() == 'text'
        websocket.send_bytes(b'bytes'); assert websocket.receive_bytes() == b'bytes'
        store.logout(login['token'])
        with pytest.raises(WebSocketDisconnect):
            websocket.receive_text()
    assert client.get('/echo').status_code == 401


def test_stopped_or_changed_runtime_invalidates_existing_cookie(gateway):
    _, client, _, _, _, fields, record, registry, _ = gateway
    connect(gateway)
    atomic_json(registry.root / (fields['workspace_id'] + '.json'), record | {'state': 'STOPPED'})
    assert client.get('/echo').status_code == 403
    atomic_json(registry.root / (fields['workspace_id'] + '.json'), record | {'generation': 2})
    (registry.socket_root / fields['workspace_id'] / '2').mkdir()
    assert client.get('/echo').status_code == 403


def test_editor_message_observed_during_full_program_edit_survives_gateway(gateway):
    from hashlib import sha256
    _, client, _, _, _, _, _, _, endpoint = gateway
    connect(gateway)
    payload = b'x' * 14417762  # Real code-server message length; no user data.
    with client.websocket_connect(endpoint.origin.replace('http://', 'ws://') + '/socket', headers={'Origin': endpoint.origin}) as websocket:
        websocket.receive_json()
        websocket.send_bytes(payload)
        received = websocket.receive_bytes()
        assert len(received) == len(payload) and sha256(received).digest() == sha256(payload).digest()
        websocket.send_text('still alive'); assert websocket.receive_text() == 'still alive'


@pytest.mark.parametrize('text', [False, True])
def test_editor_message_limit_counts_utf8_bytes_and_rejects_larger_frames(gateway, text):
    from aps_app.workspaces.gateway import IDE_MAX_MESSAGE_BYTES
    _, client, _, _, _, _, _, _, endpoint = gateway
    connect(gateway)
    with client.websocket_connect(endpoint.origin.replace('http://', 'ws://') + '/socket', headers={'Origin': endpoint.origin}) as websocket:
        websocket.receive_json()
        if text:
            websocket.send_text('я' * (IDE_MAX_MESSAGE_BYTES // 2 + 1))
        else:
            websocket.send_bytes(b'x' * (IDE_MAX_MESSAGE_BYTES + 1))
        with pytest.raises(WebSocketDisconnect) as error:
            websocket.receive_bytes()
        assert error.value.code == 1008


def test_socket_path_cannot_be_replaced_by_a_host_service_symlink(gateway, tmp_path):
    _, client, _, _, _, _, _, registry, endpoint = gateway
    connect(gateway)
    with registry.socket(endpoint) as pinned:
        endpoint.socket_path.rename(endpoint.socket_path.with_suffix('.saved'))
        endpoint.socket_path.symlink_to(tmp_path / 'unrelated-host-service')
        with httpx.Client(transport=httpx.HTTPTransport(uds=pinned), trust_env=False) as actual:
            assert actual.get('http://code-server/echo').status_code == 200
    assert client.get('/echo').json()['code'] == '1664_WORKSPACE_SOCKET_INVALID'


def test_production_registry_requires_controller_attestation(gateway):
    _, _, _, _, _, fields, _, fixture_registry, _ = gateway
    registry = WorkspaceRuntimeRegistry(fixture_registry.root, fixture_registry.socket_root,
        parent_origin=fixture_registry.parent_origin, origin_template=fixture_registry.origin_template)
    with pytest.raises(PlannerError, match='WORKSPACE_ISOLATION_UNVERIFIED'):
        registry.resolve(fields['workspace_id'])


def test_ppwms_listener_routes_only_personal_editor_origins(gateway, tmp_path, monkeypatch):
    from aps_app.adapters.web.api import create_app
    from aps_app.workspaces.provision import WorkspaceProvisioner

    _, _, _, _, _, fields, record, fixture, _ = gateway
    config_path = tmp_path / 'gateway.json'
    parent = 'http://aps.localhost:8080'
    config = {'root': str(fixture.root), 'socket_root': str(fixture.socket_root),
              'parent_origin': parent, 'origin_template': 'http://{workspace_id}.aps.localhost:8080',
              'shared_listener': True, 'launcher_config': 'operator-policy'}
    atomic_json(config_path, config)
    provisioner = Mock(spec=WorkspaceProvisioner)
    monkeypatch.setattr(WorkspaceProvisioner, 'from_file', lambda registry, path: provisioner)
    registry = WorkspaceRuntimeRegistry.from_file(config_path)
    assert registry.provisioner is provisioner and not registry.docker_host
    route = fixture.root / (fields['workspace_id'] + '.json')
    proof = dict(kind='docker', container_id='a' * 64, environment_digest='b' * 64)
    atomic_json(route, record | {'attestation': proof})
    with pytest.raises(PlannerError, match='WORKSPACE_ISOLATION_UNVERIFIED'):
        registry.resolve(fields['workspace_id'])
    proof.update(kind='rootless-podman', kernel_verified=True)
    atomic_json(route, record | {'attestation': proof})
    endpoint = registry.resolve(fields['workspace_id'])
    assert endpoint.isolation == 'ROOTLESS_PODMAN'
    app = create_app(tmp_path / 'aps', allowed_hosts=['192.0.2.1'], allow_insecure_lan=True,
                     workspace_runtime=registry)
    app.state.auth.create_user('owner', 'hosted-ide-http-password', 'admin')
    with TestClient(app, base_url=parent) as client:
        assert client.get('/health').status_code == 200
        assert client.get(endpoint.origin + '/health').status_code == 401
        assert client.get('http://other.aps.localhost:8080/health').status_code == 400
        assert client.options(endpoint.origin + '/_aps/bootstrap', headers={'Origin': parent}).status_code == 204
        assert client.options(endpoint.origin + '/_aps/bootstrap', headers={'Origin': 'http://192.0.2.1:8080'}).status_code == 403
        with pytest.raises(WebSocketDisconnect) as error:
            with client.websocket_connect(endpoint.origin.replace('http:', 'ws:') + '/socket',
                                          headers={'Origin': endpoint.origin}):
                pytest.fail('A workspace socket must require authentication')
        assert error.value.code == 1008
    with TestClient(app, base_url='http://192.0.2.1:8080') as client:
        login = client.post('/api/session/login', json={'username': 'owner', 'password': 'hosted-ide-http-password'})
        client.headers['x-csrf-token'] = login.json()['csrf_token']
        project = client.post('/api/v1/projects', json={}).json()
        base = '/api/v1/projects/' + project['project_id']
        client.post(base + '/branches', json={'revision': project['revision'], 'branch_id': 'work'})
        workspace = client.post(base + '/workspaces', json={'branch_id': 'work', 'revision': project['revision'],
                                                          'graph_name': ''}).json()
        error = client.post(base + '/workspaces/' + workspace['id'] + '/open', json={}).json()
        assert error['code'] == '1654_WORKSPACE_ORIGIN_INVALID'
        assert parent in error['message'] and 'SSH' in error['message']
        provisioner.ensure.assert_not_called()

    # Publish this account's private route to the test upstream after the launcher check.
    ws = workspace['id']
    local = registry.socket_root / ws / '1'
    local.mkdir(parents=True)
    os.link(endpoint.socket_path, local / 'ide.sock')
    atomic_json(registry.root / (ws + '.json'), record | {
        'attestation': proof, 'workspace_id': ws, 'user_id': login.json()['user']['user_id'],
        'project_id': project['project_id']})
    endpoint = provisioner.ensure.return_value = registry.resolve(ws)
    with TestClient(app, base_url=parent) as client:
        login = client.post('/api/session/login', json={'username': 'owner', 'password': 'hosted-ide-http-password'})
        client.headers['x-csrf-token'] = login.json()['csrf_token']
        answer = client.post(base + '/workspaces/' + ws + '/open', json={}).raise_for_status().json()
        assert answer['isolation'] == 'ROOTLESS_PODMAN'
        bootstrap = client.post(endpoint.origin + '/_aps/bootstrap', json={'ticket': answer['ticket']},
                                headers={'Origin': parent})
        assert bootstrap.status_code == 204
        assert client.get(endpoint.origin + '/echo').json()['host'] == urlsplit_host(endpoint.origin)
        with client.websocket_connect(endpoint.origin.replace('http:', 'ws:') + '/socket',
                                      headers={'Origin': endpoint.origin}) as socket:
            assert socket.receive_json() == {'cookie': None, 'authorization': None}
            socket.send_text('terminal')
            assert socket.receive_text() == 'terminal'
    for invalid in ({'launcher_config': None}, {'docker_host': True}, {'shared_listener': 'yes'},
                    {'origin_template': 'http://{workspace_id}.aps.localhost:8181'}):
        atomic_json(config_path, config | invalid)
        with pytest.raises(PlannerError, match='WORKSPACE_RUNTIME_CONFIG'):
            WorkspaceRuntimeRegistry.from_file(config_path)
