"""Loopback browser and IDE origins share a port in the existing Docker container."""

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from aps_app.adapters.web.api import create_app
from aps_app.workspaces.runtime import WorkspaceRuntimeRegistry


@pytest.fixture
def local_app(tmp_path):
    registry = WorkspaceRuntimeRegistry(tmp_path / 'routes', tmp_path / 'sockets',
        parent_origin='http://aps.localhost:8080', origin_template='http://{workspace_id}.aps.localhost:8080')
    registry.docker_host = True
    app = create_app(tmp_path / 'data', allow_insecure_lan=True, allowed_hosts=['127.0.0.1'],
                     workspace_runtime=registry)
    with TestClient(app, base_url='http://127.0.0.1:8080') as client:
        yield client


def test_workbench_opens_canonical_browser_origin_and_preserves_native_api(local_app):
    response = local_app.get('/workbench/?view=ide', follow_redirects=False)
    assert response.status_code == 307
    assert response.headers['location'] == 'http://aps.localhost:8080/workbench/?view=ide'
    assert local_app.get(response.headers['location']).status_code == 200
    assert local_app.get('/health').json() == {'status': 'ok', 'service': 'mission-planner'}


def test_workspace_http_and_websocket_share_the_ide_gateway(local_app, monkeypatch):
    address = 'a' * 32 + '.aps.localhost:8080'
    registry = local_app.app.state.workspace_gateway.registry
    response = local_app.options('http://' + address + '/_aps/bootstrap', headers={'Origin': registry.parent_origin})
    assert response.status_code == 204
    assert response.headers['access-control-allow-origin'] == registry.parent_origin
    assert local_app.get('http://' + address.replace(':8080', ':8081') + '/health').status_code == 400
    assert local_app.get('http://other.aps.localhost:8080/health').status_code == 400

    async def echo_socket(connection):
        await connection.accept()
        await connection.send_text('IDE')
        await connection.close()

    monkeypatch.setattr(local_app.app.state.workspace_gateway, 'websocket', echo_socket)
    with local_app.websocket_connect('ws://' + address + '/ui') as connection:
        assert connection.receive_text() == 'IDE'
    with pytest.raises(WebSocketDisconnect):
        with local_app.websocket_connect('ws://other.aps.localhost:8080/ui'):
            pass
