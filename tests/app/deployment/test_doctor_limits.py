"""The preflight accepts the observed kernel limits of the requested local image."""
import pytest

from aps_app.deploy import doctor


@pytest.mark.parametrize(('readings', 'verified'), [
    ('67108864\n0\n50000 100000\n16', True),
    ('67108864\n0\nmax 100000\n16', False),
    ('max\n0\n50000 100000\n16', False),
    ('67108864\n67108864\n50000 100000\n16', False),
    ('67108864\n0\n50000 100000\nmax', False),
    ('', False),
])
def test_limit_probe_reads_four_controls(monkeypatch, readings, verified):
    image = 'sha256:' + 'a' * 64
    def observe(command, timeout):
        assert '--pull=never' in command and '--network=none' in command
        assert command[-5:] == [image, '/sys/fs/cgroup/memory.max', '/sys/fs/cgroup/memory.swap.max',
                                '/sys/fs/cgroup/cpu.max', '/sys/fs/cgroup/pids.max']
        return {'exit_code': 0, 'message': readings}
    monkeypatch.setattr(doctor, '_probe', observe)
    assert doctor.probe_limits('podman', image)['ok'] is verified


def test_limit_probe_requires_local_immutable_id():
    with pytest.raises(ValueError, match="0379_ENVIRONMENT_IMAGE_INVALID"):
        doctor.probe_limits('podman', 'aps:latest')
