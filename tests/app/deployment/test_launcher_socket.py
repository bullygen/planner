"""A real Unix socket transports ordinary launcher receipts and durable stop/retry state."""

import json
import sys
import threading
import time
from uuid import uuid4

import pytest

from aps_app.jobs.offline.container_executor import ContainerExecutor
from aps_app.launcher.controller import Launcher
from aps_app.launcher.podman import PodmanDriver
from aps_app.launcher.policy import LaunchPolicy
from aps_app.launcher.protocol import load_key, sign_request, verify_response
from aps_app.launcher.protocol.socket_transport import listening
from aps_app.launcher.store import LaunchStore
from planner.errors import PlannerError


def test_unix_transport_preserves_signed_stop_and_read_after_restart(tmp_path, policy, request_payload, monkeypatch):
    path = tmp_path/'ipc'/'aps.sock'
    keyfile, policyfile = tmp_path/'key', tmp_path/'policy.json'
    keyfile.write_bytes(b'ab'*32)
    keyfile.chmod(0o600)
    key = load_key(keyfile)
    policyfile.write_text(json.dumps(policy))
    coord = tmp_path/'coordinator.json'
    coord.write_text(json.dumps({'format_id':'aps-coordinator-launcher-1.0', 'socket':str(path),
                                'policy':str(policyfile),'key_file':str(keyfile),'profile_id':'cpu'}))
    monkeypatch.setitem(sys.modules, 'aps_app.launcher.__main__', None)
    client = ContainerExecutor.from_config(coord).launcher
    state = tmp_path/'state'
    for action in ('stop','inspect'):
        service = Launcher(LaunchPolicy(policy), LaunchStore(state), PodmanDriver(), key)
        with listening(path, service) as server:
            thread = threading.Thread(target=server.serve_forever)
            thread.start()
            try:
                assert path.stat().st_mode & 0o777 == 0o600
                now = time.time()
                payload = request_payload | {'action':action,'issued_at':now,'expires_at':now+30,'nonce':uuid4().hex}
                receipt = verify_response(client.handle(sign_request(payload,key)),payload,key)
                assert receipt['phase']=='STOPPED' and receipt['stop_proof']=={'method':'no-create-intent'}
                with pytest.raises(PlannerError,match='LAUNCH_REPLAY'):
                    client.handle(sign_request(payload,key))
                with pytest.raises(PlannerError,match='LAUNCH_SOCKET_BUSY'):
                    with listening(path,service):
                        pytest.fail('Second listener admitted')
            finally:
                server.shutdown()
                thread.join(timeout=3)
        assert not path.exists()


def test_unix_listener_leaves_an_existing_file_intact(tmp_path):
    path = tmp_path/'occupied'
    path.write_text('user data')
    with pytest.raises(PlannerError, match='LAUNCH_SOCKET_INVALID'):
        with listening(path, None):
            pytest.fail('Replaced existing data')
    assert path.read_text()=='user data'
