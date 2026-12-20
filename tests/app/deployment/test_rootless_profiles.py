"""Installed services, ordinary workspace data and restore. No host services are started."""

from argparse import Namespace
from contextlib import closing
import json
from pathlib import Path
import sqlite3

import pytest
from cryptography.exceptions import InvalidTag

from aps_app.projects.catalogue.manifest import export_environment
from aps_app.db.database import Database
from aps_app.deploy import backup_secrets
from aps_app.deploy.initialize import import_models, initialize
from aps_app.jobs.queue.resources import ResourceStore
from planner.storage.local_project_store import digest

ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture
def deployment(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(ROOT / "deploy/profiles"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "run"))
    import rootless

    return rootless


def setup_profile(deployment, root, profile):
    root.mkdir(parents=True, exist_ok=True)
    source = root / "options.json"
    source.write_text(
        json.dumps(
            {
                "runtime_image": "registry.example/runtime@sha256:" + "a" * 64,
                "workspace_image": "registry.example/ide@sha256:" + "b" * 64,
                "tls_certificate": str(root / "cert.pem"),
                "tls_key": str(root / "tls.key"),
            }
        )
    )
    config = deployment.settings(
        Namespace(
            data_dir=root / "[Work] data",
            prefix=root / "private layers",
            config=source,
            profile=profile,
            hostname="aps.example.org",
            action="install",
        )
    )
    config.update(environment_id="cpu-fixed", postgres_user="999:999")
    return config


@pytest.mark.parametrize("profile", ["local", "server"])
def test_services_and_mounts_follow_the_profile(deployment, tmp_path, profile):
    config = setup_profile(deployment, tmp_path, profile)
    release = config["state"] / "release"
    deployment.profile_files(config, release, {"digest": "a" * 64})
    units, services = deployment.render(config, release, tmp_path / "launcher/bin/python")
    name = config["name"]
    assert set(key for key, value in units.items() if "PublishPort=" in value) == {name + "-proxy.container"}
    assert (name + "-db.container" in units) == (profile == "server")
    for kind in ("worker", "trainer"):
        worker = units[name + "-" + kind + ".container"]
        assert '"--executor" "podman"' in worker and "/keys/jobs" in worker and "/keys/ide" not in worker
    assert "/keys/jobs" not in units[name + "-api.container"]
    assert all("podman.sock" not in value for value in [*units.values(), *services.values()])
    assert not any("-gateway" in key or "-launcher-ide" in key or "-editors" in key for key in [*units, *services])
    assert not (release / "ide").exists()
    assert not (release / "gateway").exists()
    assert "APS_SCRIPT_EXECUTOR=podman" in units[name + "-worker.container"]
    assert "APS_SCRIPT_EXECUTOR=podman" in units[name + "-api.container"]
    assert "*." not in (release / "proxy/Caddyfile").read_text()


def test_restore_verifies_complete_cold_trees_before_switching(deployment, tmp_path):
    config = setup_profile(deployment, tmp_path / "original", "server")
    editor = config["state"] / "volumes/ide/one/editor/project"
    editor.mkdir(parents=True)
    (editor / "main.py").write_text("# private draft\n")
    config["data"].mkdir()
    with closing(sqlite3.connect(config["data"] / "test.sqlite")) as db:
        db.execute("CREATE TABLE samples(n INTEGER)")
        db.execute("INSERT INTO samples VALUES (19)")
        db.commit()
    (config["state"] / "pgdata").mkdir()
    (config["state"] / "pgdata/PG_VERSION").write_text("16")
    copy = tmp_path / "cold"
    deployment.capture(config, copy)
    target = setup_profile(deployment, tmp_path / "restored", "server")
    deployment.restore(target, copy)
    with closing(sqlite3.connect(target["data"] / "test.sqlite")) as db:
        assert db.execute("SELECT n FROM samples").fetchone() == (19,)
    assert (target["state"] / "volumes/ide/one/editor/project/main.py").read_text() == "# private draft\n"
    with pytest.raises(ValueError, match="пустой"):
        deployment.restore(target, copy)
    (copy / "postgres/PG_VERSION").write_text("other")
    with pytest.raises(ValueError, match="Хеши"):
        deployment.restore(target, copy, replace=True)
    assert (target["state"] / "pgdata/PG_VERSION").read_text() == "16"


def test_encrypted_secrets_bound_to_manifest(tmp_path, monkeypatch):
    material = tmp_path / "password"
    material.write_text("private-test-value")
    key = tmp_path / "recover"
    key.write_text("7" * 64)
    key.chmod(0o600)
    manifest = tmp_path / "manifest.json"
    manifest.write_text('{"test":true}')
    backup_secrets.seal(tmp_path, key, {"password": material})
    assert material.read_bytes() not in (tmp_path / "secrets.aesgcm").read_bytes()
    restored = tmp_path / "restored"
    backup_secrets.unseal(tmp_path, key, {"password": restored})
    assert restored.read_bytes() == material.read_bytes()
    manifest.write_text('{"test":false}')
    with pytest.raises(InvalidTag):
        backup_secrets.unseal(tmp_path, key, {"password": tmp_path / "other"})
    monkeypatch.setattr("sys.argv", ["restore", "unseal", str(tmp_path), str(key), json.dumps({"password": str(tmp_path / "other")})])
    with pytest.raises(SystemExit, match=r"^\d{4}_BACKUP_VERIFICATION_FAILED:"):
        backup_secrets.main()
    assert not (tmp_path / "other").exists()


def test_first_install_after_server_restore_uses_the_restored_postgres(deployment, tmp_path, monkeypatch):
    config = setup_profile(deployment, tmp_path / "restored", "server")
    state, data = config["state"], config["data"]
    state.mkdir()
    data.mkdir()
    (data / "aps.sqlite").touch()
    with pytest.raises(ValueError, match="перенос метаданных"):
        deployment.migration_source(config, {})
    config["migrate_sqlite"] = True
    assert deployment.migration_source(config, {}) == "/data/aps.sqlite"

    def restore_pg(*args, **kwargs):
        (state / "pgdata").mkdir()
        (state / "pgdata/PG_VERSION").write_text("16\n")

    monkeypatch.setattr(deployment, "restore_backup", restore_pg)
    monkeypatch.setattr(deployment, "host_python", lambda *args: "python")
    args = Namespace(
        action="restore",
        profile="server",
        backup_dir=tmp_path / "backup",
        recovery_key=tmp_path / "key",
        wheelhouse=None,
    )
    deployment.manage(config, args)
    assert deployment.migration_source(config, {}) is None
    (state / "pgdata/PG_VERSION").unlink()
    with pytest.raises(ValueError, match="восстановленный кластер"):
        deployment.migration_source(config, {})


def test_metadata_bootstrap_is_repeatable_and_pool_selects_engine_digest(tmp_path):
    # The installation command receives a manifest from an installed image.
    # Only delivery metadata is simulated here; the SQL registry and pool are real.
    original = export_environment(allow_checkout=True)
    manifest = {
        **original,
        "delivery": "installed",
        "image_ref": "registry.example/runtime@sha256:" + "d" * 64,
    }
    manifest.pop("digest")
    manifest["digest"] = digest(manifest)
    pw = tmp_path / "admin"
    pw.write_text("installation-test-password")
    capacity = {"cpu_count": 1, "rss_bytes": 512 * 1024**2, "max_jobs": 1}
    root = tmp_path / "data"
    assert initialize(root, manifest, "release", "host", capacity, pw)["revision"] == 1
    pw.unlink()
    assert initialize(root, manifest, "release", "host", capacity, pw)["revision"] == 1
    with closing(Database.for_root(root)) as db:
        (pool,) = ResourceStore(db).snapshot()["pools"]
        assert pool["revision"] == 1 and pool["executor"] == "podman"
        assert pool["environments"] == [manifest["engine_digest"]]


def test_import_preserves_approved_model_tables_on_conflict(tmp_path):
    data, source = tmp_path / "data", tmp_path / "source"
    with pytest.raises(ValueError, match=r"^\d{4}_MODEL_TABLE_MISSING: .*model_inputs"):
        import_models(data, source)
    assert not data.exists()
    tables = source / "soap/Files"
    tables.mkdir(parents=True)
    (tables / "weather.dat").write_bytes(b"original")
    import_models(data, source)
    import_models(data, source)
    (tables / "weather.dat").write_bytes(b"different")
    (tables / "earlier.dat").write_bytes(b"extra")
    with pytest.raises(ValueError, match=r"^\d{4}_MODEL_TABLE_CONFLICT: .*weather.dat"):
        import_models(data, source)
    stored = data / "projects/model-inputs/models/soap/Files"
    assert (stored / "weather.dat").read_bytes() == b"original"
    assert not (stored / "earlier.dat").exists()


@pytest.mark.parametrize("fault", ["initialize", "external-health"])
def test_failed_upgrade_restores_units_and_preserves_user_work(deployment, tmp_path, monkeypatch, fault):
    config = setup_profile(deployment, tmp_path / "installation", "local")
    state = config["state"]
    data = config["data"]
    (state / "volumes/ide").mkdir(parents=True)
    data.mkdir()
    science = data / "observation"
    science.write_text("before")

    def release(name):
        directory = state / "releases" / name
        directory.mkdir(parents=True)
        return {
            "identity": name,
            "profile": "local",
            "release": str(directory),
            "launcher_python": "python",
            "configuration": {
                key: str(value) if isinstance(value, Path) else value for key, value in config.items()
            },
            "quadlets": {config["name"] + "-api.container": name},
            "services": {},
        }

    old, new = release("original"), release("candidate")
    monkeypatch.setattr(deployment, "service", lambda *args, **kwargs: None)
    monkeypatch.setattr(deployment, "stop_controls", lambda *_: None)
    monkeypatch.setattr(deployment, "shutdown", lambda *_: None)
    monkeypatch.setattr(deployment, "postgres_ready", lambda *_: None)
    monkeypatch.setattr(deployment, "backup", lambda c, p, python: deployment.capture(c, p))
    monkeypatch.setattr(
        deployment,
        "restore_backup",
        lambda c, p, key, python, replace: deployment.restore(c, p, replace=replace),
    )
    starts = []

    def init(c, path, previous):
        if path.name == "candidate" and fault == "initialize":
            science.write_text("incomplete migration")
            raise RuntimeError(fault)

    def start(c):
        starts.append(c["release_path"].name)
        if c["release_path"].name == "candidate" and fault == "external-health":
            science.write_text("saved after proxy start")
            raise RuntimeError(fault)

    monkeypatch.setattr(deployment, "initialize", init)
    monkeypatch.setattr(deployment, "start_roles", start)
    deployment.write_units(config, {}, old)
    deployment.store_json(state / "deployment.json", old)
    with pytest.raises(RuntimeError, match=fault):
        deployment.switch(config, old, new, "python")
    deployment.verify_units(config, old, old)
    assert (
        json.loads((state / "deployment.json").read_text()) == old
        and not (state / "activation.json").exists()
    )
    assert starts[-1] == "original"
    assert science.read_text() == ("before" if fault == "initialize" else "saved after proxy start")


def test_new_site_backup_needs_only_project_store(deployment, tmp_path):
    config = setup_profile(deployment, tmp_path / "source", "local")
    config["data"].mkdir()
    (config["data"] / "project").write_text("saved")
    copy = tmp_path / "cold"
    deployment.capture(config, copy)
    assert not (copy / "editors").exists()
    target = setup_profile(deployment, tmp_path / "restored", "local")
    deployment.restore(target, copy)
    assert (target["data"] / "project").read_text() == "saved"
