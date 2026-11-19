"""Signed launch plans are constrained artifacts, not evidence of a running container."""

from copy import deepcopy

import pytest
from aps_app.launcher.policy import LaunchPolicy
from aps_app.launcher.protocol import attempt_identity, load_key, sign_request, verify_request

from planner.errors import PlannerError

KEY = b'fixture-launcher-key-not-a-deployment-secret'


@pytest.fixture
def request_payload():
    job = 'a' * 32
    return {'format_id': 'aps-launcher-request-1.0', 'action': 'start', 'job_id': job, 'generation': 1,
        'request_sha256': 'b' * 64, 'environment_digest': 'c' * 64, 'profile_id': 'cpu',
        'volumes': {role: f'{job}.1.{role}' for role in ('input', 'workspace')},
        'limits': {'cpu_count': 1, 'rss_bytes': 256 * 1024**2, 'pids': 64, 'wall_time_s': 30},
        'issued_at': 1000, 'expires_at': 1030, 'nonce': 'd' * 32}


@pytest.fixture
def policy(tmp_path):
    return {'format_id': 'aps-launch-policy-1.0', 'volumes_root': str(tmp_path / 'job volumes'),
        'images': {'c' * 64: 'registry.example/aps@sha256:' + 'e' * 64},
        'profiles': {'cpu': {'cpu_count': 2, 'rss_bytes': 512 * 1024**2, 'pids': 128,
                              'wall_time_s': 60, 'tmpfs_bytes': 64 * 1024**2}}}


def test_signed_identity_is_stable_for_retries_and_plan_has_fixed_boundaries(request_payload, policy):
    verified = verify_request(sign_request(request_payload, KEY), KEY, now=1001)
    renewed = request_payload | {'nonce': 'f' * 32, 'issued_at': 1002, 'expires_at': 1032}
    assert attempt_identity(verified) == attempt_identity(verify_request(sign_request(renewed, KEY), KEY, now=1003))
    plan = LaunchPolicy(policy).plan(verified, uid=1000, gid=1000)
    assert plan['execution_status'] == 'NOT_STARTED' and plan['required_before_start']
    args = plan['argv']
    assert args[:3] == ['podman', '--remote=false', 'create']
    assert {'--network=none', '--read-only=true', '--read-only-tmpfs=false', '--cap-drop=ALL',
            '--security-opt=no-new-privileges', '--pull=never', '--cgroup-conf=memory.swap.max=0',
            '--unsetenv-all', '--pid=private', '--cgroupns=private'} <= set(args)
    assert args.count('--volume') == 2 and '--privileged' not in args
    assert args[args.index('--timeout') + 1] == '30'
    assert 'APS_DATABASE_URL' not in ' '.join(args) and 'PYTHONPATH' not in ' '.join(args)
    assert args[-8:] == ['-I', '-B', '-m', 'aps_app.jobs.offline_process', '--input', '/input', '--work', '/workspace/work']


@pytest.mark.parametrize('change', [
    {'job_id': '../../home'}, {'generation': True}, {'nonce': ''},
    {'volumes': {'input': '/home', 'workspace': '/'}}, {'command': 'arbitrary shell'},
    {'expires_at': 1000}, {'expires_at': 1200}, {'issued_at': 1010, 'expires_at': 1020},
])
def test_malformed_signed_requests_are_rejected(request_payload, change):
    with pytest.raises(PlannerError):
        verify_request(sign_request(request_payload | change, KEY), KEY, now=1001)


def test_tampering_and_other_keys_are_rejected(request_payload):
    packet = sign_request(request_payload, KEY)
    with pytest.raises(PlannerError, match='LAUNCH_AUTH_INVALID'):
        verify_request(packet, b'other-fixture-key' * 4, now=1001)
    packet['payload']['limits']['cpu_count'] = 2
    with pytest.raises(PlannerError, match='LAUNCH_AUTH_INVALID'):
        verify_request(packet, KEY, now=1001)


def test_policy_rejects_unregistered_image_limits_and_root_user(request_payload, policy):
    rules = LaunchPolicy(policy)
    with pytest.raises(PlannerError, match='LAUNCH_PROFILE_UNAVAILABLE'):
        rules.plan(request_payload | {'environment_digest': 'f' * 64}, uid=1000, gid=1000)
    with pytest.raises(PlannerError, match='LAUNCH_LIMIT_EXCEEDED'):
        rules.plan(request_payload | {'limits': request_payload['limits'] | {'cpu_count': 3}}, uid=1000, gid=1000)
    with pytest.raises(PlannerError, match='LAUNCH_ROOTLESS_REQUIRED'):
        rules.plan(request_payload, uid=0, gid=0)
    bad = deepcopy(policy)
    bad['images']['c' * 64] = 'registry.example/aps:latest'
    with pytest.raises(PlannerError, match='LAUNCH_POLICY_INVALID'):
        LaunchPolicy(bad)


def test_volume_symlink_escape_is_rejected(request_payload, policy, tmp_path):
    root = tmp_path / 'job volumes'
    root.mkdir()
    (root / request_payload['job_id']).symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(PlannerError, match='LAUNCH_VOLUME_UNSAFE'):
        LaunchPolicy(policy).plan(request_payload, uid=1000, gid=1000)


def test_key_permissions_and_symlinks_are_checked(tmp_path):
    key = tmp_path / 'launcher.key'
    key.write_text('b' * 64 + '\n')
    key.chmod(0o600)
    assert load_key(key) == bytes.fromhex('b' * 64)
    key.chmod(0o644)
    with pytest.raises(PlannerError, match='LAUNCH_KEY_INVALID'):
        load_key(key)
    key.chmod(0o600)
    link = tmp_path / 'link'
    link.symlink_to(key)
    with pytest.raises(PlannerError, match='LAUNCH_KEY_INVALID'):
        load_key(link)
