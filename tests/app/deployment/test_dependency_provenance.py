"""Numerical library changes, markers, missing extras and dependency cycles."""
from pathlib import Path

import pytest


def test_worker_cannot_silently_import_a_different_checkout(tmp_path, monkeypatch):
    from aps_app.jobs import job_entrypoint
    actual = Path(job_entrypoint.__file__).resolve().parents[1]
    monkeypatch.setenv('MISSION_PLANNER_EXPECTED_PACKAGE_ROOT', str(tmp_path))
    with pytest.raises(RuntimeError, match='0383_ENVIRONMENT_MISMATCH: .*different APS package'):
        job_entrypoint.verify_package_root()
    monkeypatch.setenv('MISSION_PLANNER_EXPECTED_PACKAGE_ROOT', str(actual))
    assert job_entrypoint.verify_package_root() == actual
    monkeypatch.delenv('MISSION_PLANNER_EXPECTED_PACKAGE_ROOT')
    assert job_entrypoint.verify_package_root() == actual


def test_delivery_rejects_an_incompatible_optional_wheel_before_inventory(tmp_path, monkeypatch):
    from zipfile import ZipFile
    from scripts.app import check_supply_chain

    wheels = tmp_path / 'wheels'
    wheels.mkdir()
    for name in ('asc_mission_planner', 'aps_app', 'asc_soap_adapter'):
        with ZipFile(wheels / f'{name}-999.0-py3-none-any.whl', 'w') as archive:
            archive.writestr(f'{name}-999.0.dist-info/METADATA', f'Name: {name.replace("_", "-")}\nVersion: 999.0\n')
    output = tmp_path / 'inventory.json'
    monkeypatch.setattr('sys.argv', ['check_supply_chain', '--delivery', str(tmp_path), '--output', str(output)])
    with pytest.raises(RuntimeError, match='asc-soap-adapter'):
        check_supply_chain.main()
    assert not output.exists()
