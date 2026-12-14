"""Транзакция deploy на файлах и модели служб; Podman, native и наука не запускаются."""

import importlib.util
import io
import json
import subprocess
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest

SPEC = importlib.util.spec_from_file_location("aps_deploy_rollback", Path(__file__).parents[3] / "deploy/profiles/deploy.py")
deploy = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(deploy)


def deployment(tmp_path, monkeypatch, *, previous=True, failure=None, rollback_failure=None):
    """start сохраняет уже активный image, как systemd: одного возврата файлов мало."""
    root = tmp_path / "install"
    root.mkdir()
    repository = tmp_path / "repository"
    lock = repository / "external/dependency_manifests/sources.lock.json"
    lock.parent.mkdir(parents=True)
    lock.write_text("{}")
    from tests.app.deployment import runtime_receipt
    installed = runtime_receipt(repository, 'a' * 40)
    config = {"install_root": str(root), "allowed_hosts": ["new.example.org"], "allow_insecure_lan": True}
    units = tmp_path / "quadlet"
    units.mkdir()
    (units / "unrelated.container").write_text("unrelated workload")
    old_units = {name + ".container": deploy.unit_text(name[4:], "old-image", config) for name in deploy.SERVICE_NAMES}
    receipt = {"revision": "old-revision", "images": {"runtime": "old-image"}, "units": old_units}
    native = root / "external/spacecraft/soap_runtime/status.json"
    native.parent.mkdir(parents=True)
    if previous:
        for name, content in old_units.items():
            (units / name).write_text(content)
        deploy.save_json(root / "deployment.json", receipt)
        deploy.save_json(native, {"active": {"release": "old-native"}})
    # Пользовательские данные переживают как первую установку, так и обновление.
    project = root / "data/project-fixture.json"
    project.parent.mkdir(parents=True, exist_ok=True)
    project.write_text('{"user_data":true}')
    running = {name: "old-image" if previous else None for name in deploy.SERVICE_NAMES}
    events = []
    stop_count = 0

    def command(args, **kwargs):
        nonlocal stop_count
        if args[:2] == ["systemctl", "--user"]:
            action = args[2]
            if action == "show":
                assert kwargs["capture"]
                return "active" if running[args[-1].removesuffix(".service")] else "inactive"
            if action == "daemon-reload":
                events.append("reload")
                return 0
            assert args[3:] == [name + ".service" for name in deploy.SERVICE_NAMES]
            events.append(action)
            if action == "stop":
                stop_count += 1
                if ((failure == "stop" and stop_count == 1)
                        or (rollback_failure == "stop" and stop_count >= 2)):
                    return 1
                for name in running:
                    running[name] = None
                return 0
            assert action == "start"
            for name in running:
                text = (units / (name + ".container")).read_text()
                image = next(line[6:] for line in text.splitlines() if line.startswith("Image="))
                if not running[name]:
                    running[name] = image
                if ((image == "new-image" and failure == "start")
                        or (image == "old-image" and rollback_failure == "start")):
                    raise RuntimeError("start failed: " + image)
            return 0
        assert args[:2] == ["podman", "run"]
        if "/opt/aps/check_runtime.py" in args:
            assert not events
            return json.dumps(installed)
        if "-m" in args:
            assert args[-1] in ('tests/app', 'tests/planner') and 'pythonpath=.' in args
            assert not events
            return 0
        assert args[-1].endswith(".rollback()")
        assert not any(running.values()), "Native изменяется только после остановки всех ролей"
        assert "--memory=4G" in args and "--memory-swap=4G" in args and "--network=none" in args
        events.append("native-rollback")
        if rollback_failure == "native":
            raise RuntimeError("native rollback failed")
        if rollback_failure != "wrong-native":
            deploy.save_json(native, {"active": {"release": "old-native"}})
        return 0

    def initialize(*_):
        assert not any(running.values())
        events.append("initialize")
        deploy.save_json(native, {"active": {"release": "new-native"}})
        if failure == "initialize":
            raise RuntimeError("initialize failed")

    def health():
        assert len(set(running.values())) == 1 and all(running.values())
        image = running["aps-web"]
        events.append("health:" + image)
        if ((image == "new-image" and failure == "health")
                or (image == "old-image" and rollback_failure == "health")):
            raise RuntimeError("health failed: " + image)

    monkeypatch.setattr(deploy, "command", command)
    monkeypatch.setattr(deploy, "fetch", lambda *_: (repository, "a" * 40))
    monkeypatch.setattr(deploy, "build", lambda *_: {"runtime": "new-image", "builder": "builder-image"})
    monkeypatch.setattr(deploy, "unit_directory", lambda: units)
    monkeypatch.setattr(deploy, "initialize", initialize)
    monkeypatch.setattr(deploy, "health", health)
    if failure == "units":
        def partial_install(*_):
            (units / "aps-web.container").write_text("Image=new-image\n")
            raise RuntimeError("units failed")
        monkeypatch.setattr(deploy, "install_units", partial_install)
    if failure == "receipt":
        original_save = deploy.save_json
        def save(path, value):
            if path == root / "deployment.json":
                raise OSError("receipt failed")
            original_save(path, value)
        monkeypatch.setattr(deploy, "save_json", save)
    return SimpleNamespace(root=root, config=config, running=running, events=events, units=units,
                           old_units=old_units, receipt=receipt, native=native, project=project)


@pytest.mark.parametrize("previous", [False, True])
@pytest.mark.parametrize("failure", ["initialize", "units", "start", "health", "receipt"])
def test_failed_activation_restores_files_and_running_images(tmp_path, monkeypatch, previous, failure):
    state = deployment(tmp_path, monkeypatch, previous=previous, failure=failure)
    with pytest.raises((RuntimeError, OSError), match="failed"):
        deploy.up(state.config, state.root)
    assert set(state.running.values()) == ({"old-image"} if previous else {None})
    assert (state.units / "unrelated.container").read_text() == "unrelated workload"
    assert state.project.read_text() == '{"user_data":true}'
    if previous:
        assert json.loads((state.root / "deployment.json").read_text()) == state.receipt
        assert json.loads(state.native.read_text())["active"] == {"release": "old-native"}
        assert state.events.index("native-rollback") > state.events.index("stop", 1)
        assert state.events[-2:] == ["start", "health:old-image"]
        for name, content in state.old_units.items():
            assert (state.units / name).read_text() == content
    else:
        assert not (state.root / "deployment.json").exists()
        assert not any((state.units / (name + ".container")).exists() for name in deploy.SERVICE_NAMES)
        assert "native-rollback" not in state.events
        assert state.events[-2:] == ["stop", "reload"]


@pytest.mark.parametrize("previous", [False, True])
def test_success_commits_only_the_healthy_installation(tmp_path, monkeypatch, previous):
    state = deployment(tmp_path, monkeypatch, previous=previous)
    deploy.up(state.config, state.root)
    assert set(state.running.values()) == {"new-image"}
    assert state.events == ["stop", "initialize", "reload", "start", "health:new-image"]
    receipt = json.loads((state.root / "deployment.json").read_text())
    assert receipt["revision"] == "a" * 40 and receipt["images"]["runtime"] == "new-image"
    assert len(receipt["source_lock_sha256"]) == 64
    if previous:
        assert json.loads((state.root / "previous-deployment.json").read_text()) == state.receipt


def test_refused_initial_stop_never_changes_native_or_units(tmp_path, monkeypatch):
    state = deployment(tmp_path, monkeypatch, failure="stop")
    with pytest.raises(RuntimeError, match="Остановка aps-web"):
        deploy.up(state.config, state.root)
    assert state.events == ["stop"]
    assert set(state.running.values()) == {"old-image"}
    assert json.loads(state.native.read_text())["active"] == {"release": "old-native"}
    assert json.loads((state.root / "deployment.json").read_text()) == state.receipt
    for name, content in state.old_units.items():
        assert (state.units / name).read_text() == content


def test_rollback_preserves_actual_unit_edits(tmp_path, monkeypatch):
    state = deployment(tmp_path, monkeypatch, failure="health")
    path = state.units / "aps-worker.container"
    modified = path.read_text() + "# Настройка администратора\n"
    path.write_text(modified)
    with pytest.raises(RuntimeError, match="health failed"):
        deploy.up(state.config, state.root)
    assert path.read_text() == modified
    assert json.loads((state.root / "deployment.json").read_text()) == state.receipt


@pytest.mark.parametrize("rollback_failure", ["native", "wrong-native", "start", "health", "stop"])
def test_rollback_errors_are_reported_and_partial_start_is_stopped(tmp_path, monkeypatch, rollback_failure):
    state = deployment(tmp_path, monkeypatch, failure="health", rollback_failure=rollback_failure)
    with pytest.raises(ExceptionGroup, match="Активация и восстановление") as error:
        deploy.up(state.config, state.root)
    assert "health failed: new-image" in str(error.value.exceptions[0])
    assert json.loads((state.root / "deployment.json").read_text()) == state.receipt
    assert state.events[-1] == "stop"
    if rollback_failure == "stop":
        assert "native-rollback" not in state.events
        assert json.loads(state.native.read_text())["active"] == {"release": "new-native"}
        assert len(error.value.exceptions) == 3
    else:
        assert not any(state.running.values())


def test_quadlet_directory_respects_xdg_without_touching_other_services(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    directory = tmp_path / "config/containers/systemd"
    assert deploy.unit_directory() == directory
    directory.mkdir(parents=True)
    (directory / "other.container").write_text("user workload")
    (directory / "aps-web.container").write_text("operator settings")
    snapshot = deploy.read_units()
    commands = []
    monkeypatch.setattr(deploy, "command", lambda args: commands.append(args))
    deploy.install_units({"install_root": str(tmp_path), "allowed_hosts": ["host"]}, "new-image")
    deploy.restore_units(snapshot)
    assert (directory / "aps-web.container").read_text() == "operator settings"
    assert sorted(path.name for path in directory.iterdir()) == ["aps-web.container", "other.container"]
    assert commands == [["systemctl", "--user", "daemon-reload"]] * 2


@pytest.mark.parametrize("tls", [False, True])
def test_health_reads_running_container_host_and_tls(tmp_path, monkeypatch, tls):
    """Выполнить только код HTTP-пробы с подставным ответом; сеть не используется."""
    monkeypatch.setenv("MISSION_PLANNER_ALLOWED_HOSTS", "previous.example.org,alias.example.org")
    real_is_file = Path.is_file
    monkeypatch.setattr(Path, "is_file", lambda path: tls if str(path).startswith("/run/tls/") else real_is_file(path))
    requests = []
    def urlopen(request, *, context, timeout):
        requests.append(request)
        assert request.full_url == ("https" if tls else "http") + "://127.0.0.1:8000/health"
        assert request.get_header("Host") == "previous.example.org"
        assert (context is not None) == tls and timeout == 5
        return io.BytesIO(b'{"service":"mission-planner","status":"ok"}')
    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    def run(args, **_):
        assert args[:5] == ["podman", "exec", "aps-web", "python", "-c"]
        exec(compile(args[-1], "container-health", "exec"), {})
        return subprocess.CompletedProcess(args, 0)
    monkeypatch.setattr(deploy.subprocess, "run", run)
    deploy.health()
    assert len(requests) == 1


def test_health_failure_has_a_deadline_without_waiting_in_test(monkeypatch):
    times = iter([0, 0, 61])
    monkeypatch.setattr(deploy.time, "monotonic", lambda: next(times))
    waits = []
    monkeypatch.setattr(deploy.time, "sleep", waits.append)
    monkeypatch.setattr(deploy.subprocess, "run", lambda args, **_: subprocess.CompletedProcess(args, 1))
    with pytest.raises(RuntimeError, match="health"):
        deploy.health(timeout=60)
    assert waits == [1]
