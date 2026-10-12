"""Воспроизводимые native patches на крошечном локальном Git repo; без сети/сборки."""

import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess

import pytest


def fixture(tmp_path, monkeypatch):
    path = Path(__file__).resolve().parents[1] / "scripts/dependencies.py"
    spec = importlib.util.spec_from_file_location("dependency_script", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "REPOSITORY", tmp_path)
    source = tmp_path / "external/gds"
    source.mkdir(parents=True)
    (source / "fixture.txt").write_text("original\n")
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=source, text=True, stderr=subprocess.DEVNULL).strip()
    git("init")
    git("add", "fixture.txt")
    git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-m", "fixture")
    git("remote", "add", "origin", "https://example.invalid/gds.git")
    patch = tmp_path / "external/patches/fixture.patch"
    patch.parent.mkdir()
    patch.write_text("--- a/fixture.txt\n+++ b/fixture.txt\n@@ -1 +1 @@\n-original\n+patched\n")
    lock = {"repositories": {"gds": {"url": "https://example.invalid/gds.git", "commit": git("rev-parse", "HEAD"),
        "package_version": "0.1.0+aps.1", "patches": [{"path": "external/patches/fixture.patch",
        "sha256": hashlib.sha256(patch.read_bytes()).hexdigest()}]}}}
    return module, source, patch, lock, git


def test_locked_patch_preserves_upstream_and_reuses_identical_source_for_resume(tmp_path, monkeypatch):
    module, original, patch, lock, git = fixture(tmp_path, monkeypatch)
    staged = module.stage_gds(lock)
    assert (original / "fixture.txt").read_text() == "original\n" and not git("status", "--porcelain")
    assert (staged / "fixture.txt").read_text() == "patched\n"
    timestamp = (staged / "fixture.txt").stat().st_mtime_ns
    assert module.stage_gds(lock) == staged
    assert (staged / "fixture.txt").stat().st_mtime_ns == timestamp
    (staged / "fixture.txt").write_text("changed build copy\n")
    module.stage_gds(lock)
    assert (staged / "fixture.txt").read_text() == "patched\n"
    receipt = json.loads((staged.parent / "source-receipt.json").read_text())
    assert receipt["configuration"] == lock["repositories"]["gds"]
    assert receipt["files_sha256"]["fixture.txt"] == hashlib.sha256(b"patched\n").hexdigest()


def test_modified_patch_or_upstream_cannot_be_used_for_a_locked_wheel(tmp_path, monkeypatch):
    module, original, patch, lock, git = fixture(tmp_path, monkeypatch)
    patch.write_text(patch.read_text() + "tamper")
    with pytest.raises(RuntimeError, match="patch"):
        module.stage_gds(lock)
    (original / "fixture.txt").write_text("upstream local edit\n")
    with pytest.raises(RuntimeError, match="checkout"):
        module.stage_gds(lock)
