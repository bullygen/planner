"""Workspace lifecycle with a signed launcher and a synthetic container transport."""
import hashlib
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import pytest

from aps_app.launcher.controller import Launcher
from aps_app.launcher.store import LaunchStore
from aps_app.workspaces.entrypoint import open_project
from aps_app.workspaces.launch import WorkspaceDriver, WorkspacePolicy
from aps_app.workspaces.provision import WorkspaceProvisioner
from aps_app.workspaces.runtime import WorkspaceRuntimeRegistry
from planner.errors import PlannerError
from .test_launcher_policy import KEY
from .test_launcher_recovery import Runtime

OWNER = 'u:' + 'a' * 32


class EditorTransport(Runtime):
    name = None

    def create(self, plan):
        super().create(plan)
        self.name = plan['name']
        self.snapshot['id'] = hashlib.sha256(self.name.encode()).hexdigest()

    def inspect(self, plan, container):
        return super().inspect(plan, container) if self.name == plan['name'] else None

    def verify_kernel(self, plan, snapshot):
        super().verify_kernel(plan, snapshot)
        return {'method': 'linux-cgroup-v2-proc', 'namespaces': {'pid': 123}, 'fixture': True}


class Sources:
    def read(self, project, actor, workspace):
        assert actor == OWNER

    def export(self, project, actor, workspace):
        self.read(project, actor, workspace)
        result = io.BytesIO()
        with ZipFile(result, 'w') as archive:
            archive.writestr('main.py', '# saved in Git\n')
            archive.writestr('.aps/workspace.json', json.dumps({'id': workspace, 'project_id': project}))
        return result.getvalue()


@pytest.fixture
def editor(policy):
    with TemporaryDirectory(prefix='aps-ide-') as temporary:
        root = Path(temporary)
        settings = dict(policy, format_id='aps-workspace-launch-policy-1.0', socket_root=str(root/'s'),
                        bootstrap_root=str(root/'b'), network='aps-ide-api', idle_timeout_s=30)
        plan = WorkspacePolicy(settings)
        registry = WorkspaceRuntimeRegistry(root/'routes', root/'s', parent_origin='https://aps.example',
            origin_template='https://{workspace_id}.ide.example', bootstrap_root=root/'b')
        transport = EditorTransport()
        launcher = Launcher(plan, LaunchStore(root/'ledger'), transport, KEY)
        yield WorkspaceProvisioner(registry, launcher, 'cpu', 'c' * 64, 1), transport, plan


def test_reopen_and_resume_preserve_drafts_and_count_unconfirmed_stops(editor):
    coordinator, runtime, policy = editor
    workspace = '1' * 32
    project = 'aps_' + 'a' * 32
    source = Sources()
    first = coordinator.ensure(source, project, OWNER, workspace)
    assert first.generation == 1 and runtime.creates == runtime.starts == 1
    paths = policy.paths(workspace, 1)
    folder = open_project(paths['workspace'], paths['input']/'workspace.zip')
    (folder/'main.py').write_text('# unsaved on server\n')
    assert coordinator.ensure(source, project, OWNER, workspace).generation == first.generation
    with pytest.raises(PlannerError, match='WORKSPACE_CAPACITY'):
        coordinator.ensure(source, project, OWNER, '2' * 32)
    runtime.stop(None)
    runtime.descendants = True
    with pytest.raises(PlannerError, match='LAUNCH_STOP_UNCONFIRMED'):
        coordinator.ensure(source, project, OWNER, workspace)
    assert runtime.starts == 1
    runtime.descendants = False
    second = coordinator.ensure(source, project, OWNER, workspace)
    assert second.generation == 2 and runtime.starts == 2 and second.socket_path != first.socket_path
    paths = policy.paths(workspace, 2)
    assert open_project(paths['workspace'], paths['input']/'workspace.zip') == folder
    assert (folder/'main.py').read_text() == '# unsaved on server\n'
    with pytest.raises(PlannerError, match='WORKSPACE_RUNTIME_CHANGED'):
        coordinator.stop(source, project, OWNER, workspace, first.generation)
    revoked = []
    assert coordinator.stop(source, project, OWNER, workspace, second.generation,
                            revoke_tokens=lambda *args: revoked.append(args))['state'] == 'STOPPED'
    assert revoked == [(OWNER, project, workspace)] and coordinator.occupied() == 0
    with pytest.raises(PlannerError, match='WORKSPACE_RUNTIME_CHANGED'):
        coordinator.ensure(source, project, OWNER, workspace, expected_generation=second.generation)
    assert runtime.starts == 2


def test_workspace_input_and_internal_network_checked_before_podman_start(editor, monkeypatch):
    coordinator, runtime, policy = editor
    workspace = '1' * 32
    binding = coordinator._stage(Sources(), 'aps_' + 'a' * 32, OWNER, workspace, 1)
    plan = policy.plan({**binding, 'action': 'start'}, uid=1000, gid=1000)
    assert '--network=aps-ide-api' in plan['argv'] and '--cap-drop=ALL' in plan['argv']
    assert '--idle' in plan['argv'] and 'aps_app.workspaces.entrypoint' in plan['argv']
    assert all('podman.sock' not in option for option in plan['argv'])
    driver = WorkspaceDriver()
    monkeypatch.setattr(driver, 'check_host', lambda: None)
    monkeypatch.setattr(driver, 'check_image', lambda image: None)
    network = {'name': 'aps-ide-api', 'internal': True, 'driver': 'bridge'}
    monkeypatch.setattr(driver, '_run', lambda args: (0, json.dumps([network])))
    driver.prepare(plan, binding)
    network['internal'] = False
    with pytest.raises(PlannerError, match='LAUNCH_NETWORK_UNSAFE'):
        driver.prepare(plan, binding)
    network['internal'] = True
    with pytest.raises(PlannerError, match='LAUNCH_INPUT_CHANGED'):
        driver.prepare(plan, {**binding, 'request_sha256': '0' * 64})
    runtime.limits_ok = False
    with pytest.raises(PlannerError, match='LAUNCH_LIMITS_UNCONFIRMED'):
        coordinator.ensure(Sources(), 'aps_' + 'a' * 32, OWNER, workspace)
    assert not (coordinator.registry.root / (workspace + '.json')).exists()


def test_restarted_editor_updates_clean_files_without_replacing_private_work(tmp_path):
    volume = tmp_path / 'volume'
    volume.mkdir()
    archive = tmp_path / 'source.zip'
    def publish(files):
        with ZipFile(archive, 'w') as source:
            for name, text in files.items():
                source.writestr(name, text)
            source.writestr('.aps/workspace.json', '{}')
        return open_project(volume, archive)
    folder = publish({'main.py':'first', 'draft.py':'old', 'gone.py':'old', 'removed.py':'old'})
    (folder/'draft.py').write_text('private')
    (folder/'gone.py').unlink()
    (folder/'assets').write_text('private file')
    publish({'main.py':'updated', 'draft.py':'remote', 'gone.py':'changed', 'extra.py':'new', 'assets/sub/data':'remote'})
    assert (folder/'main.py').read_text() == 'updated' and (folder/'extra.py').read_text() == 'new'
    assert (folder/'draft.py').read_text() == 'private' and not (folder/'gone.py').exists()
    assert (folder/'removed.py').read_text() == 'old' and (folder/'assets').is_file()
