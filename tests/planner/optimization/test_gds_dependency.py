"""Установка публичного GDS: источник и wheel проверяются без запуска компилятора."""

import importlib.util
import json
from pathlib import Path
import subprocess
from zipfile import ZipFile

import pytest


@pytest.fixture
def checkout(tmp_path, monkeypatch):
    path = Path(__file__).resolve().parents[3] / "scripts/planner/dependencies.py"
    spec = importlib.util.spec_from_file_location("dependency_script", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    (tmp_path / "pyproject.toml").write_bytes((module.REPOSITORY / "pyproject.toml").read_bytes())
    monkeypatch.setattr(module, "REPOSITORY", tmp_path)
    lock = module.read_lock()
    gds = lock["repositories"]["gds"]
    source = module.checkout_path(gds)
    source.mkdir(parents=True)
    (source / "fixture.txt").write_text("original\n")
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=source, text=True, stderr=subprocess.DEVNULL).strip()
    git("init")
    git("add", "fixture.txt")
    git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-m", "fixture")
    gds.update(url="https://example.invalid/gds.git", commit=git("rev-parse", "HEAD"))
    git("remote", "add", "origin", gds["url"])
    return module, source, lock, git


def test_build_uses_clean_checkout_and_records_only_produced_wheel(checkout, monkeypatch):
    module, source, lock, git = checkout
    original_run = subprocess.run
    calls = []
    def run(arguments, **kwargs):
        if arguments[0] == "git":
            return original_run(arguments, **kwargs)
        calls.append(arguments)
        assert arguments[-1] == str(source)
        destination = Path(arguments[arguments.index("--wheel-dir") + 1])
        version = lock["repositories"]["gds"]["package_version"]
        with ZipFile(destination / f"asc_gds-{version}-py3-none-any.whl", "w") as wheel:
            wheel.writestr(f"asc_gds-{version}.dist-info/METADATA", f"Name: asc-gds\nVersion: {version}\n")
    monkeypatch.setattr(subprocess, "run", run)
    receipts = module.build_gds_wheel(lock)
    assert len(calls) == 1
    assert receipts[0]["source"] == lock["repositories"]["gds"]
    assert receipts == json.loads((module.REPOSITORY / "build/wheels/receipts.json").read_text())
    assert (source / "fixture.txt").read_text() == "original\n"
    assert not git("status", "--porcelain")


def test_modified_checkout_cannot_be_used_for_locked_wheel(checkout):
    module, source, lock, _ = checkout
    (source / "fixture.txt").write_text("local edit\n")
    with pytest.raises(RuntimeError, match="checkout"):
        module.build_gds_wheel(lock)


def test_wrong_revision_is_rejected_before_build(checkout):
    module, _, lock, _ = checkout
    lock["repositories"]["gds"]["commit"] = "0" * 40
    with pytest.raises(RuntimeError, match="checkout"):
        module.build_gds_wheel(lock)
