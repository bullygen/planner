"""Isolate the MuJoCo tutorial and the temporary SOAP installation in tests that request them."""

import importlib.util
import sys
from pathlib import Path

import pytest

from planner import MissionPlanner
from planner.domain import MissionProject
from planner.plugins.builtin import application_plugin
from planner.storage.local_project_store import atomic_json


@pytest.fixture
def module():
    name = 'mujoco_adapter_contract_test'
    spec = importlib.util.spec_from_file_location(name, Path('tutorials/mechanics/01_mujoco_example.py'))
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
        yield module
    finally:
        del sys.modules[name]


def planner_for(module, intent):
    project = MissionProject(name='native-mechanism-check')
    project.add_item(intent)
    return MissionPlanner(project, plugins=(application_plugin(), module.application_plugin()))


@pytest.fixture(autouse=True)
def isolated_soap(tmp_path, monkeypatch):
    """Реальная установленная эфемерида не читается ни в одном из этих тестов."""
    root = tmp_path / "soap"
    (root / "build").mkdir(parents=True)
    (root / "data/Files").mkdir(parents=True)
    (root / "build/soap").write_bytes(b"fake-native-v1")
    (root / "data/Files/ephemeris.txt").write_text("fixture-v1")
    atomic_json(root / "status.json", {"active": {"commit": "fixture", "installed_at": "old"}})
    monkeypatch.setenv("MISSION_PLANNER_SOAP_ROOT", str(root))
    monkeypatch.setenv("MISSION_PLANNER_DATA", str(tmp_path / "app-data"))
    monkeypatch.setattr("planner.plugins.twin.spacecraft.soap_storage.catalogue_root", lambda *_: root / "data")
    return root
