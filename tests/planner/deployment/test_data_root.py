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


@pytest.mark.parametrize('marker', ['projects/old/project.json', 'system/jobs.sqlite', 'aps.sqlite'])
def test_existing_installation_keeps_its_root(tmp_path, monkeypatch, marker):
    saved = tmp_path / 'data' / marker
    saved.parent.mkdir(parents=True)
    saved.write_bytes(b'original')
    assert default_root() == Path('data')
    chosen = []
    monkeypatch.setattr(dependencies, 'REPOSITORY', tmp_path)
    monkeypatch.setattr(dependencies, 'verify_assets', lambda runtime, data_root: chosen.append(data_root))
    monkeypatch.setattr(sys, 'argv', ['dependencies.py', 'verify-assets'])
    dependencies.main()
    assert chosen == [catalogue_root()]
    assert SoapAdapter().validate({}, native=False).run_directory.is_relative_to(tmp_path / 'data')
    assert default_root() == Path('data')
    assert saved.read_bytes() == b'original'


def test_legacy_standalone_history_is_still_available(tmp_path):
    run = tmp_path / 'data/system/simulators/soap/history/old'
    run.mkdir(parents=True)
    (run / 'result.json').write_text('{"run_id":"old"}')
    assert SoapAdapter().history() == ({'run_id': 'old'},)
