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
    assert 'APS_WORKSPACE_CONNECTION_FILE=/run/aps-connection/connection.json' in args


def test_image_update_preserves_owned_generation_and_rejects_a_mismatch(tmp_path, monkeypatch):
    h = module()
    old, new = 'sha256:' + '3'*64, 'sha256:' + '4'*64
    workspace = 'b'*32
    value = dict(id='a'*32, workspace=workspace, generation=1, action='start')
    instance = {'Image': old, 'Id': 'c'*64, 'State': {'Running': True}, 'Config': {'Image': old}}
    calls = []
    def docker(*args):
        calls.append(args)
        return ''
    def verify(data, who, generation, expected):
        if data['Image'] != expected:
            raise ValueError('image mismatch')
    monkeypatch.setattr(h, 'docker', docker)
    monkeypatch.setattr(h, 'verify', verify)
    monkeypatch.setattr(h, 'existing', lambda *args: instance if any(c[0] == 'run' for c in calls) else None)
    assert h.operate(value, old, tmp_path)['state'] == 'running'
    assert h.operate({**value, 'action': 'inspect'}, new, tmp_path)['image'] == old[7:]
    instance['Image'] = new
    with pytest.raises(ValueError):
        h.operate(value, new, tmp_path)
    assert not any(c[0] in ('rm', 'stop', 'kill') for c in calls)


@pytest.mark.parametrize('trusted', [True, False])
def test_generation_only_record_uses_verified_local_image(tmp_path, monkeypatch, trusted):
    import json
    h = module()
    old, new = 'sha256:' + '3'*64, 'sha256:' + '4'*64
    workspace = 'b'*32
    record = tmp_path / workspace
    record.write_text('7')
    value = dict(id='a'*32, workspace=workspace, generation=7, action='inspect')
    instance = {'Image': old, 'Id': 'c'*64, 'State': {'Running': True}, 'Config': {'Image': old}}
    monkeypatch.setattr(h, 'existing', lambda *args: instance)
    def docker(*args):
        assert args[:2] == ('image', 'inspect')
        return json.dumps(['aps-local-workspace:' + '1'*40 + '-' + '2'*12] if trusted else ['other/image:latest'])
    monkeypatch.setattr(h, 'docker', docker)
    monkeypatch.setattr(h, 'verify', lambda data, who, generation, expected: (
        None if data['Image'] == expected else pytest.fail('must verify recorded image')))
    if trusted:
        assert h.operate(value, new, tmp_path)['image'] == old[7:]
        assert old in record.read_text()
    else:
        with pytest.raises(ValueError):
            h.operate(value, new, tmp_path)
        assert record.read_text() == '7'
