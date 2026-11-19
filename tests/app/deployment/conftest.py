"""Application deployment protocol fixtures; no live container runtime."""

import pytest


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
