"""Numerical library changes, markers, missing extras and dependency cycles."""
from pathlib import Path

import pytest


def test_worker_cannot_silently_import_a_different_checkout(tmp_path, monkeypatch):
    from aps_app.jobs import job_entrypoint
    actual = Path(job_entrypoint.__file__).resolve().parents[1]
    monkeypatch.setenv('MISSION_PLANNER_EXPECTED_PACKAGE_ROOT', str(tmp_path))
    with pytest.raises(RuntimeError, match='different APS package'):
        job_entrypoint.verify_package_root()
    monkeypatch.setenv('MISSION_PLANNER_EXPECTED_PACKAGE_ROOT', str(actual))
    assert job_entrypoint.verify_package_root() == actual
    monkeypatch.delenv('MISSION_PLANNER_EXPECTED_PACKAGE_ROOT')
    assert job_entrypoint.verify_package_root() == actual
