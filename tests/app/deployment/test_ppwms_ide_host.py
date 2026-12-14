"""One host launcher and two views of the private PPWMS bind mount."""
import importlib.util
import json
from pathlib import Path
import tempfile

import pytest

from aps_app.workspaces.launch import WorkspacePolicy
from aps_app.workspaces.runtime import WorkspaceRuntimeRegistry

ROOT = Path(__file__).resolve().parents[3]
IMAGE = 'localhost/aps-editor@sha256:' + 'b' * 64


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / 'deploy' / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_ppwms_gateway_selected_at_normal_start(tmp_path, monkeypatch):
    service = load('container_service')
    monkeypatch.delenv('APS_WORKSPACE_GATEWAY_CONFIG', raising=False)
    gateway = tmp_path / 'ide-podman/gateway.json'
    gateway.parent.mkdir()
    gateway.write_text('{}')
    def setting():
        return service.service_environment(tmp_path, '193.232.4.137', 'test', state=tmp_path)['APS_WORKSPACE_GATEWAY_CONFIG']
    assert setting() == str(gateway)
    monkeypatch.setenv('APS_WORKSPACE_GATEWAY_CONFIG', '/operator/other.json')
    assert setting() == '/operator/other.json'


def test_only_the_selected_experiment_can_supply_wheels(tmp_path):
    host = load('ppwms-ide')
    labels = {'ppwms.managed': 'true', 'ppwms.name': 'aps'}
    mount = dict(Type='bind', Source=str(tmp_path), Destination='/workspace', RW=True)
    data = dict(Config={'Labels':labels}, State={'Running':True}, Mounts=[mount])
    source = tmp_path / 'obs/repository/build/container'
    release = source / 'releases' / ('a'*32)
    (release/'wheels').mkdir(parents=True)
    (release/'installation.json').write_text(json.dumps({'source_commit':'c'*40, 'runtime':{'status':'passed'}}))
    (source/'active').symlink_to('/workspace/obs/repository/build/container/releases/' + release.name)
    assert host.workspace(data) == tmp_path
    assert host.active_wheels(tmp_path, 'obs', 'c'*40) == release / 'wheels'
    with pytest.raises(ValueError):
        host.active_wheels(tmp_path, 'obs', 'd'*40)
    for wrong in ('..','../obs','/obs',''):
        with pytest.raises(ValueError):
            host.active_wheels(tmp_path, wrong, 'c'*40)
    for bad in [dict(data, Mounts=[mount,mount]),dict(data, Config={'Labels':{}}),
                dict(data, Mounts=[dict(mount,Type='volume')]),dict(data,Mounts=[mount,dict(mount,Destination='/workspace/obs')])]:
        with pytest.raises(ValueError):
            host.workspace(bad)
    (source/'active').unlink()
    (source/'active').symlink_to('/workspace/another/repository/build/container/releases/' + release.name)
    with pytest.raises(ValueError):
        host.active_wheels(tmp_path,'obs','c'*40)


def test_policies_use_same_image_and_only_private_paths():
    host = load('ppwms-ide')
    with tempfile.TemporaryDirectory() as temp:
        base=Path(temp)
        shared=base/'shared'
        state=base/'host'
        state.mkdir(mode=0o700)
        name='aps-ide-test'
        gateway=host.configure(shared, shared, state, name, IMAGE, 4)
        one=(shared/'key').read_bytes()
        assert gateway==host.configure(shared, shared, state, name, IMAGE, 4)
        assert one==(shared/'key').read_bytes() and (shared/'key').stat().st_mode & 0o777==0o600
        assert gateway['shared_listener'] and not gateway.get('docker_host')
        assert gateway['parent_origin']=='http://aps.localhost:8080'
        target=base/'gateway.json'
        target.write_text(json.dumps(gateway))
        registry=WorkspaceRuntimeRegistry.from_file(target)
        assert registry.provisioner.max_running==4
        policy=WorkspacePolicy(json.loads((state/'policy.json').read_text()))
        assert policy.images==registry.provisioner.launcher.policy.images
        assert policy.paths('a'*32,1)==registry.provisioner.launcher.policy.paths('a'*32,1)
        assert not any(state in p.parents for p in policy.paths('a'*32,1).values())
        with pytest.raises(ValueError):
            host.configure(base/('b'*98),shared,state,name,IMAGE,3)


def test_private_relay_and_launcher_units(tmp_path):
    host=load('ppwms-ide')
    units=host.units('aps-ide-test',tmp_path,tmp_path/'share',tmp_path/'venv/bin/python','193.232.4.137')
    assert len(units)==4
    combined='\n'.join(units.values())
    assert 'aps_app.launcher' in combined and '193.232.4.137:8080' in combined
    assert '--network-alias=aps.localhost' in combined and 'SocketMode=0600' in combined
    assert '--userns=keep-id' in combined and '--user=' in combined
    assert 'podman.sock' not in combined and '--privileged' not in combined and '--publish' not in combined


def test_reinstall_keeps_the_image_for_previous_workspace_generations(tmp_path):
    host=load('ppwms-ide')
    base=tmp_path/'share'
    private=tmp_path/'host'
    private.mkdir(mode=0o700)
    host.configure(base,Path('/workspace/.aps-ide-test'),private,'aps-ide-test',IMAGE,2)
    updated=IMAGE.replace('b'*64,'c'*64)
    host.configure(base,Path('/workspace/.aps-ide-test'),private,'aps-ide-test',updated,2)
    for folder in (base,private):
        policy=json.loads((folder/'policy.json').read_text())
        assert policy['images']=={'b'*64:IMAGE,'c'*64:updated}
    assert json.loads((base/'coordinator.json').read_text())['environment_digest']=='c'*64


def test_host_wires_installed_ppwms_and_probes_editor_network(tmp_path, monkeypatch):
    from types import SimpleNamespace
    host = load('ppwms-ide')
    import ppwms_ide_image

    cfg=SimpleNamespace(container='alpha', experiment='obs', slots=5, address='193.232.4.137')
    with tempfile.TemporaryDirectory() as work:
        root=Path(work)
        container=root/'obs/repository/build/container'
        release=container/'releases'/('d'*32)
        (release/'wheels').mkdir(parents=True)
        (release/'installation.json').write_text(json.dumps({'source_commit':'c'*40, 'runtime':{'status':'passed'}}))
        (container/'active').symlink_to('/workspace/obs/repository/build/container/releases/' + release.name)
        saved=[]
        def engine(*args, **kwargs):
            saved.append(args)
            if args[0]=='info':
                return json.dumps({'host':{'security':{'rootless':True},'cgroupVersion':'v2'}})
            if args[:2]==('container','inspect'):
                return json.dumps([dict(Config={'Labels':{'ppwms.managed':'true'}},State={'Running':True},
                    Mounts=[dict(Type='bind',Source=str(root),Destination='/workspace',RW=True)])])
            if args[:2]==('network','exists'):
                return SimpleNamespace(returncode=0)
            if args[:2]==('network','inspect'):
                return json.dumps([dict(internal=True,driver='bridge',dns_enabled=True)])
            if args[0]=='run':
                assert not (container/'ide-podman/gateway.json').exists()
                return
            raise AssertionError(args)
        monkeypatch.setattr(host,'podman',engine)
        monkeypatch.setattr(host,'pull_pinned',lambda *args:None)
        monkeypatch.setattr(host,'activate',lambda *args:None)
        monkeypatch.setattr(host.subprocess,'check_output',lambda *args,**kwargs:'c'*40)
        monkeypatch.setattr(ppwms_ide_image,'prepare',lambda *args:(IMAGE,tmp_path/'python'))
        monkeypatch.setenv('XDG_STATE_HOME',str(tmp_path))
        host.install(cfg)
        assert any(cmd[0]=='run' and IMAGE in cmd and '--network' in cmd for cmd in saved)
        gateway=json.loads((container/'ide-podman/gateway.json').read_text())
        assert gateway['shared_listener'] and gateway['launcher_config'].startswith('/workspace/.aps-ide-')
        assert str(root) not in str(gateway)
