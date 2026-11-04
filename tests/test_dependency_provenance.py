"""Numerical library changes, markers, missing extras and dependency cycles."""

from email.message import Message
from pathlib import Path

import pytest

from mission_planner.app import provenance


def test_declared_dependency_closure_captures_numerics_without_unrelated_packages(monkeypatch):
    versions = {'aps': '1', 'numpy': '2', 'scipy': '3', 'msb-arch': '4', 'plugin': '5'}
    requirements = {'aps': ['NumPy>=2', 'scipy', 'msb_arch', 'plugin[feature]; extra == "research"',
                            'missing; extra == "gpu"', 'wrong-python; python_version < "2"'],
                    'numpy': ['aps'], 'scipy': ['numpy'], 'msb-arch': [],
                    'plugin': ['absent-leaf; extra == "feature"', 'unselected; extra == "unused"']}
    info = Message(); info['Provides-Extra'] = 'research'; info['Provides-Extra'] = 'gpu'
    monkeypatch.setattr(provenance.metadata, 'metadata', lambda name: info)
    def installed(name):
        if name not in versions:
            raise provenance.metadata.PackageNotFoundError(name)
        return versions[name]
    monkeypatch.setattr(provenance.metadata, 'version', installed)
    monkeypatch.setattr(provenance.metadata, 'requires', lambda name: requirements[name])
    before = provenance.dependency_versions('aps')
    assert before == {'aps': '1', 'numpy': '2', 'scipy': '3', 'msb_arch': '4',
                      'plugin': '5', 'missing': None, 'absent-leaf': None}
    versions['unrelated'] = '900'
    assert provenance.dependency_versions('aps') == before
    versions['numpy'] = '2.1'
    assert provenance.dependency_versions('aps') != before


def test_current_inventory_records_actual_scientific_stack():
    result = provenance.dependency_versions()
    assert result['numpy'] and result['scipy'] and result['astropy'] and result['pyerfa']
    assert result['asc-gds'] == '0.2.0'
    assert result['msb_arch'] == '3.1.2'


def test_worker_cannot_silently_import_a_different_checkout(tmp_path, monkeypatch):
    from mission_planner.app import job_entrypoint
    actual = Path(job_entrypoint.__file__).resolve().parents[1]
    monkeypatch.setenv('MISSION_PLANNER_EXPECTED_PACKAGE_ROOT', str(tmp_path))
    with pytest.raises(RuntimeError, match='different APS package'):
        job_entrypoint.verify_package_root()
    monkeypatch.setenv('MISSION_PLANNER_EXPECTED_PACKAGE_ROOT', str(actual))
    assert job_entrypoint.verify_package_root() == actual
    monkeypatch.delenv('MISSION_PLANNER_EXPECTED_PACKAGE_ROOT')
    assert job_entrypoint.verify_package_root() == actual
