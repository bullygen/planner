"""Проверяемые границы launcher: secret isolation, rootless units, Git fast-forward."""

import importlib.util
import json
import subprocess
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location("aps_deploy", Path(__file__).parents[3] / "deploy" / "deploy.py")
deploy = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(deploy)


def configuration(tmp_path):
    """Ключи существуют только как test paths; содержимое никогда не подаётся runtime."""
    return {"repository_url": "git@example.org:org/aps.git", "branch": "main", "deploy_key": str(tmp_path / "key"),
            "known_hosts": str(tmp_path / "known_hosts"), "install_root": str(tmp_path / "install"),
            "allowed_hosts": ["planner.example.org"], "tls_certificate": str(tmp_path / "cert"), "tls_key": str(tmp_path / "tlskey")}


def test_units_are_offline_without_deploy_key(tmp_path):
    """Runtime роли не получают SSH key, host sockets или floating tags."""
    config = deploy.validate(configuration(tmp_path))
    for role in ("web", "worker", "trainer"):
        text = deploy.unit_text(role, "sha256:" + "a" * 64, config)
        assert "Pull=never" in text and "UserNS=keep-id:uid=10001,gid=10001" in text
        assert config["deploy_key"] not in text and "podman.sock" not in text
        assert "ReadOnly=true" in text and "MemoryMax=" in text
        assert "MemorySwapMax=0" in text and "OOMPolicy=kill" in text
        assert "PodmanArgs=--memory=" in text and "MISSION_PLANNER_RESOURCE_CAPS=" in text
        if role != "web":
            assert "Network=none" in text and "PublishPort" not in text
    with pytest.raises(ValueError, match="SSH"):
        deploy.validate({**config, "repository_url": "https://example.org/aps"})
    with pytest.raises(ValueError, match="HTTPS"):
        deploy.validate({**config, "tls_key": None})
    configured = deploy.validate({**config, "job_limits": {"wall_time_s": 600, "simulator_calls": 20}})
    assert "MISSION_PLANNER_JOB_LIMITS" in deploy.unit_text("worker", "sha256:" + "a" * 64, configured)
    with pytest.raises(ValueError, match="job_limits"):
        deploy.validate({**config, "job_limits": {"rss_bytes": -1}})


def test_build_limits_are_configurable_and_passed_to_both_stages(tmp_path, monkeypatch):
    """Только формирование команд; Podman/build/native code не запускаются."""
    config = deploy.validate({**configuration(tmp_path), 'build_memory': '6G', 'build_cpus': 3, 'build_jobs': 2})
    calls = []
    monkeypatch.setattr(deploy, 'command', lambda argv, **kwargs: calls.append(argv) or 'sha256:fixture')
    deploy.build(tmp_path, 'a' * 40, config)
    builds = [args for args in calls if args[:2] == ['podman', 'build']]
    assert len(builds) == 2
    for args in builds:
        assert '--memory=6G' in args and '--memory-swap=6G' in args
        assert '--cpu-quota=300000' in args and '--jobs=1' in args and 'BUILD_JOBS=2' in args
        assert 'APS_BUILD_GIT_COMMIT=' + 'a'*40 in args
    with pytest.raises(ValueError, match='build_jobs'):
        deploy.validate({**config, 'build_jobs': 4})


def test_secret_removed_when_git_fails(tmp_path, monkeypatch):
    """Отказ fetch не оставляет созданный private key secret в Podman store."""
    calls = []
    monkeypatch.setattr(deploy, "command", lambda argv, **kw: calls.append(argv) or "created")
    with pytest.raises(RuntimeError, match="fetch failed"), deploy.secret_file(tmp_path / "private-key"):
        raise RuntimeError("fetch failed")
    assert calls[0][:3] == ["podman", "secret", "create"]
    assert calls[1][:3] == ["podman", "secret", "rm"]
    assert calls[0][3] == calls[1][3]


@pytest.mark.parametrize("fault", [None, 'status', 'revision', 'app', 'manual'])
def test_runtime_wheel_check_precedes_service_stop(tmp_path, monkeypatch, fault):
    """Негодный runtime не останавливает старую установку; успешный сохраняет evidence."""
    config = deploy.validate(configuration(tmp_path))
    manifests = tmp_path / "external/dependency_manifests"
    manifests.mkdir(parents=True)
    (manifests / "sources.lock.json").write_text("{}")
    images = {"builder": "sha256:builder", "runtime": "sha256:runtime"}
    from tests.app.deployment import runtime_receipt
    result = runtime_receipt(tmp_path, 'a' * 40)
    if fault == 'status':
        result['status'] = 'failed'
    elif fault == 'revision':
        result['planner_source']['git_commit'] = 'b' * 40
    elif fault == 'app':
        (tmp_path / 'src/app/backend/aps_app/__init__.py').write_text('# other revision\n')
    elif fault == 'manual':
        result['docs_checked'] = False
    calls, service_actions = [], []
    monkeypatch.setattr(deploy, "fetch", lambda *_: (tmp_path, "a" * 40))
    monkeypatch.setattr(deploy, "build", lambda *_: images)
    def run(argv, **kwargs):
        calls.append(argv)
        if argv[:3] == ["systemctl", "--user", "show"]:
            return "inactive"
        if kwargs.get("capture"):
            assert service_actions == []
            return json.dumps(result)
        return 0
    monkeypatch.setattr(deploy, "command", run)
    monkeypatch.setattr(deploy, "control_services", lambda action, **_: service_actions.append(action))
    monkeypatch.setattr(deploy, "initialize", lambda *_: None)
    monkeypatch.setattr(deploy, "unit_directory", lambda: tmp_path / "quadlet")
    monkeypatch.setattr(deploy, "install_units", lambda *_: {})
    monkeypatch.setattr(deploy, "health", lambda *_: None)
    if fault is None:
        deploy.up(config, tmp_path)
        assert service_actions == ["stop", "start"]
        assert json.loads((tmp_path / "deployment.json").read_text())["runtime_check"] == result
    else:
        with pytest.raises(RuntimeError, match="Runtime image"):
            deploy.up(config, tmp_path)
        assert service_actions == []
        assert not (tmp_path / "deployment.json").exists()
    check = next(args for args in calls if "/opt/aps/check_runtime.py" in args)
    assert images["runtime"] in check and images["builder"] not in check
    assert "-I" in check and "--network=none" in check and "--read-only" in check
    assert check[-4:] == ['--docs-root', '/opt/aps/docs', '--expected-planner-revision', 'a'*40]
    assert "--memory=4G" in check and "--memory-swap=4G" in check
    assert "-v" not in check and "--secret" not in check


def test_fetch_script_fast_forward_and_dirty_refusal(tmp_path, monkeypatch):
    """Реальный Git: повторный pull обновляет commit, tracked edits не удаляются."""
    remote, source, workspace = [tmp_path / name for name in ("remote.git", "source", "workspace")]
    workspace.mkdir()
    def git(*args, cwd=None):
        return subprocess.check_output(["git", *map(str, args)], cwd=cwd, stderr=subprocess.DEVNULL, text=True).strip()
    git("init", "--bare", remote)
    git("clone", remote, source)
    git("config", "user.name", "Test", cwd=source)
    git("config", "user.email", "test@example.invalid", cwd=source)
    git("checkout", "-b", "main", cwd=source)
    (source / "data.txt").write_text("first")
    git("add", "data.txt", cwd=source)
    git("commit", "-m", "first", cwd=source)
    git("push", "origin", "main", cwd=source)
    monkeypatch.setenv("APS_GIT_URL", str(remote))
    monkeypatch.setenv("APS_GIT_BRANCH", "main")
    script = deploy.FETCH_SCRIPT.replace("/workspace", str(workspace))
    exec(compile(script, "fetch-test", "exec"), {})
    first = (workspace / "revision.txt").read_text()
    (source / "data.txt").write_text("second")
    git("commit", "-am", "second", cwd=source)
    git("push", "origin", "main", cwd=source)
    exec(compile(script, "fetch-test", "exec"), {})
    assert (workspace / "revision.txt").read_text() != first
    (workspace / "repository" / "data.txt").write_text("user edit")
    with pytest.raises(RuntimeError, match="локальные изменения"):
        exec(compile(script, "fetch-test", "exec"), {})
    assert (workspace / "repository" / "data.txt").read_text() == "user edit"
