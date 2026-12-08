"""Real HTTP/WS over Unix sockets; the editor remains outside the APS origin."""

import asyncio
import json
import os
import tempfile
import threading
import time
from pathlib import Path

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
