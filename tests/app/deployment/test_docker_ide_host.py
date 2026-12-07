"""Contract of the host-owned Docker IDE command builder."""
import importlib.util
from pathlib import Path
import pytest


def module():
    spec = importlib.util.spec_from_file_location('docker_ide_host', Path(__file__).resolve().parents[3] / 'deploy/docker-ide-host.py')
    host = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(host)
    return host


def test_request_cannot_choose_image_arguments_mounts_or_host_paths():
    h = module()
    valid = dict(id='a'*32, workspace='b'*32, generation=2, action='start')
    assert h.request(valid) == valid
    for extra in [dict(workspace='../other'), dict(generation=True), dict(action='exec'), dict(image='ubuntu'), dict(generation=-1)]:
        with pytest.raises(ValueError):
            h.request({**valid, **extra})
    image = 'sha256:' + '3'*64
    args = h.arguments(valid['workspace'], 2, image)
    assert '--read-only' in args and '--cap-drop=ALL' in args and '--security-opt=no-new-privileges' in args
    for limit in ['--cpus=1', '--memory=768m', '--memory-swap=768m', '--pids-limit=128', '--user=10001:10001']:
        assert limit in args
    mounts = [value for before, value in zip(args, args[1:]) if before == '--mount']
    assert len(mounts) == 4 and all('source=aps-install' in value and 'volume-subpath=build/container/ide-docker/' in value for value in mounts)
    assert image in args and 'aps_app.workspaces.entrypoint' in args
