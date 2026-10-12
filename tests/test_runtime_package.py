"""Проверка установленной поставки отвергает изменённые файлы и editable metadata."""

import base64
import hashlib
import importlib.util
from importlib.metadata import PathDistribution
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location("aps_runtime_check", Path(__file__).parents[1] / "scripts/check_runtime.py")
runtime = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(runtime)


def test_installed_record_rejects_changed_or_missing_file(tmp_path, monkeypatch):
    """Изменение установленного JS и потеря файла блокируют приёмку wheel."""
    info = tmp_path / "fixture-1.0.dist-info"
    info.mkdir()
    (info / "METADATA").write_text("Name: fixture\nVersion: 1.0\n")
    asset = tmp_path / "mission_planner/ui/app.js"
    asset.parent.mkdir(parents=True)
    asset.write_bytes(b"original")
    digest = base64.urlsafe_b64encode(hashlib.sha256(asset.read_bytes()).digest()).rstrip(b"=").decode()
    (info / "RECORD").write_text(f"mission_planner/ui/app.js,sha256={digest},8\n")
    monkeypatch.setattr(runtime.metadata, "distribution", lambda _: PathDistribution(info))
    assert runtime.installed_files("fixture") == ("1.0", {asset})
    asset.write_bytes(b"modified")
    with pytest.raises(RuntimeError, match="изменилось"):
        runtime.installed_files("fixture")
    asset.unlink()
    with pytest.raises(FileNotFoundError):
        runtime.installed_files("fixture")


def test_editable_install_is_not_runtime_wheel(tmp_path, monkeypatch):
    """PEP 660 metadata с import hook не подменяют список файлов wheel."""
    info = tmp_path / "fixture-1.0.dist-info"
    info.mkdir()
    (info / "METADATA").write_text("Name: fixture\nVersion: 1.0\n")
    (info / "RECORD").write_text("__editable__.fixture.pth,,\n")
    monkeypatch.setattr(runtime.metadata, "distribution", lambda _: PathDistribution(info))
    with pytest.raises(RuntimeError, match="editable/source"):
        runtime.installed_files("fixture")
