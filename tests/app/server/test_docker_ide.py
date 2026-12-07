"""Existing-container IDE uses the scopes and tickets of a registered account."""
import json
from concurrent.futures import ThreadPoolExecutor

import pytest

from aps_app.workspaces.runtime import WorkspaceRuntimeRegistry
from planner.errors import PlannerError


def test_operator_can_enable_docker_editor(tmp_path):
    base = tmp_path / 'ide-docker'
    base.mkdir()
    config = base / 'gateway.json'
    config.write_text(json.dumps({
        'root': str(base / 'routes'), 'socket_root': str(base / 'sockets'),
        'bootstrap_root': str(base / 'bootstrap'), 'parent_origin': 'http://aps.localhost:8080',
        'origin_template': 'http://{workspace_id}.aps.localhost:8080', 'docker_host': True}))
    registry = WorkspaceRuntimeRegistry.from_file(config)
    assert registry.provisioner.max_running >= 2
    assert registry.parent_origin == 'http://aps.localhost:8080'


def test_host_acknowledges_only_valid_workspace_requests(tmp_path):
    from aps_app.workspaces.docker_bridge import DockerRequests

    requests = DockerRequests(tmp_path)
    workspace = 'a' * 32
    with ThreadPoolExecutor() as pool:
        running = pool.submit(requests.submit, 'inspect', workspace, 1)
        message = requests.next()
        assert message['workspace'] == workspace and message['action'] == 'inspect'
        assert message['generation'] == 1
        requests.reply(message['id'], {'state': 'stopped'})
        assert running.result() == {'state': 'stopped'}
    with pytest.raises((ValueError, PlannerError)):
        requests.submit('inspect', 'unknown', 0)
