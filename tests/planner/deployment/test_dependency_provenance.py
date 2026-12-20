"""Numerical library changes, markers, missing extras and dependency cycles."""

from email.message import Message
from pathlib import Path
import re
import subprocess
import sys
from zipfile import ZipFile

import pytest
from packaging.requirements import Requirement

from planner.runtime import provenance
from scripts.planner import dependencies


@pytest.mark.parametrize('action,option,code', [
    ('status', '--prepare-only', r'\d{4}_BUILD_PREPARE_ACTION'),
    ('wheel', '--with-science', r'\d{4}_BUILD_SCIENCE_ACTION'),
    ('soap', '--soap-root', '1224_SOAP_LAYOUT_INVALID'),
])
def test_invalid_dependency_options_stop_before_build(tmp_path, action, option, code):
    args = [sys.executable, '-I', dependencies.__file__, action, option]
    if action == 'soap':
        args.extend([tmp_path / 'runtime', '--data-root', tmp_path])
    result = subprocess.run(args, cwd=tmp_path, text=True, capture_output=True)
    assert result.returncode == 2 and not list(tmp_path.iterdir())
    assert re.search(code + ': .*' + option, result.stderr)


@pytest.mark.parametrize('package', ['asc-soap-adapter', 'asc-gds'])
def test_build_rejects_mismatched_metadata_before_publishing(tmp_path, monkeypatch, package):
    lock = dependencies.read_lock()
    version = next(line.split('==')[1] for line in (dependencies.MANIFESTS / 'requirements.lock').read_text().splitlines()
                   if line.startswith(package + '=='))
    name = package.replace('-', '_') + '-' + version
    (tmp_path / 'pyproject.toml').write_bytes((dependencies.REPOSITORY / 'pyproject.toml').read_bytes())
    adapter = Path('external/spacecraft/soap_adapter/src/soap_adapter/data/source.json')
    (tmp_path / adapter).parent.mkdir(parents=True)
    (tmp_path / adapter).write_bytes((dependencies.REPOSITORY / adapter).read_bytes())
    monkeypatch.setattr(dependencies, 'REPOSITORY', tmp_path)
    monkeypatch.setattr(dependencies, 'source_state', lambda *_: {'state': 'locked'})

    def build(args, **kwargs):
        destination = Path(args[args.index('--wheel-dir') + 1])
        with ZipFile(destination / f'{name}-py3-none-any.whl', 'w') as archive:
            archive.writestr(f'{name}.dist-info/METADATA', f'Name: {package}\nVersion: 999.0\n')

    monkeypatch.setattr(dependencies.subprocess, 'run', build)
    with pytest.raises(RuntimeError, match=f'^2465_BUILD_WHEEL_IDENTITY: {package}'):
        if package == 'asc-gds':
            dependencies.build_gds_wheel(lock)
        else:
            dependencies.build_soap_adapter_wheel()
    assert not list((tmp_path / 'build/wheels').iterdir())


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
    selected = [Requirement('plugin[feature]'), Requirement('plugin[unused]'), Requirement('msb_arch')]
    assert provenance.requirement_versions(selected) == {
        'plugin': '5', 'absent-leaf': None, 'unselected': None, 'msb-arch': '4'}
    versions['unrelated'] = '900'
    assert provenance.dependency_versions('aps') == before
    versions['numpy'] = '2.1'
    assert provenance.dependency_versions('aps') != before


def test_current_inventory_records_actual_scientific_stack():
    result = provenance.dependency_versions()
    assert result['numpy'] and result['scipy'] and result['astropy'] and result['pyerfa']
    assert result['asc-gds'] == '0.3.0'
    assert result['msb_arch'] == '3.3.0'
