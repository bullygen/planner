"""Checking SOAP availability must not write into the working directory."""

import sys
from pathlib import Path

import pytest
from soap_adapter import SoapAdapter

from planner.plugins.twin.spacecraft.soap_storage import catalogue_root
from planner.storage.layout import default_root
from scripts.planner import dependencies


@pytest.fixture(autouse=True)
def isolated_checkout(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv('MISSION_PLANNER_DATA', raising=False)
    monkeypatch.delenv('MISSION_PLANNER_SOAP_ROOT', raising=False)


@pytest.mark.parametrize('cwd', ['.', 'src/planner'])
def test_soap_inspection_creates_nothing(tmp_path, monkeypatch, cwd):
    directory = tmp_path / cwd
    directory.mkdir(parents=True, exist_ok=True)
    monkeypatch.chdir(directory)
    api = SoapAdapter()
    api.status()
    assert api.history() == ()
    assert not list(directory.iterdir())


@pytest.mark.parametrize('configured', [False, True])
def test_first_validation_saves_history_under_application_root(tmp_path, monkeypatch, configured):
    if configured:
        monkeypatch.setenv('MISSION_PLANNER_DATA', str(tmp_path / 'configured'))
    root = tmp_path / ('configured' if configured else 'build/aps')
    result = SoapAdapter().validate({}, native=False)
    assert result.run_directory.is_relative_to(root)
    assert SoapAdapter().history()[0]['run_id'] == result.run_id
    assert not Path('data').exists()


def test_planner_and_soap_use_only_the_configured_installation(tmp_path, monkeypatch):
    unrelated = tmp_path / 'data/projects/other/project.json'
    unrelated.parent.mkdir(parents=True)
    unrelated.write_bytes(b'original')
    chosen = []
    monkeypatch.setattr(dependencies, 'REPOSITORY', tmp_path)
    monkeypatch.setattr(dependencies, 'verify_assets', lambda runtime, data_root: chosen.append(data_root))
    monkeypatch.setattr(sys, 'argv', ['dependencies.py', 'verify-assets'])
    dependencies.main()
    assert chosen == [catalogue_root()] == [tmp_path / 'build/aps/projects/model-inputs/models/soap']
    assert SoapAdapter().simulator.data_root == tmp_path / default_root() / 'system/simulators/soap'
    assert unrelated.read_bytes() == b'original'
