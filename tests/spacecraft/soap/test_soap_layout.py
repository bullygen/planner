"""Installed code relocation keeps scientific input/history bytes unchanged."""

import hashlib
import json
from pathlib import Path

import pytest

from soap_adapter import SoapSimulator
from soap_adapter.errors import SoapAdapterError
from soap_adapter.relocation import relocate_installation


def legacy(tmp_path):
    root = tmp_path / 'data/system/simulators/soap'
    for name in ('source', 'build', 'libs', 'Files', 'history/old-run', 'previous/source', 'previous/build'):
        (root / name).mkdir(parents=True)
    (root / 'build/soap').write_bytes(b'opaque installed binary fixture')
    (root / 'build/soap').chmod(0o755)
    (root / 'previous/build/soap').write_bytes(b'opaque previous binary')
    (root / 'source/model.cpp').write_text('// installed source fixture\n')
    (root / 'libs/static.a').write_bytes(b'opaque library')
    (root / 'Files/ephemeris.dat').write_bytes(b'scientific input fixture')
    (root / 'history/old-run/input.json').write_text('{"preserve":"original paths and hashes"}\n')
    for folder in ('source', 'previous/source'):
        for name in ('Files', 'libs'):
            (root / folder / name).symlink_to(root / name, target_is_directory=True)
    checksum = hashlib.sha256((root / 'build/soap').read_bytes()).hexdigest()
    (root / 'status.json').write_text(json.dumps({'state': 'READY', 'active': {
        'binary_sha256': checksum, 'source_policy': 'adapter-managed', 'certified': True}}))
    return root


def data_bytes(root):
    return {str(p.relative_to(root)): p.read_bytes() for folder in ('Files', 'history')
            for p in (root / folder).rglob('*') if p.is_file()}


def test_runtime_move_preserves_io_and_relinks_code_dependencies(tmp_path):
    data = legacy(tmp_path)
    before = data_bytes(data)
    runtime = tmp_path / 'external/spacecraft/soap_runtime'
    receipt = relocate_installation(old_root=data, runtime=runtime, data_root=data)
    assert data_bytes(data) == before
    assert {p.name for p in data.iterdir()} == {'Files', 'history'}
    assert hashlib.sha256((runtime / 'build/soap').read_bytes()).hexdigest() == receipt['binary_sha256']
    assert (runtime / 'source/Files').resolve() == data / 'Files'
    assert (runtime / 'source/libs').resolve() == runtime / 'libs'
    assert (runtime / 'previous/source/libs').resolve() == runtime / 'libs'
    assert json.loads((runtime / 'status.json').read_text())['state'] == 'READY'


def test_failed_move_restores_code_and_preserves_history(tmp_path, monkeypatch):
    from soap_adapter import relocation
    data = legacy(tmp_path)
    before = data_bytes(data)
    original = relocation.shutil.move
    def move(source, destination):
        if Path(source) == data / 'libs':
            raise OSError('controlled relocation failure')
        return original(source, destination)
    monkeypatch.setattr(relocation.shutil, 'move', move)
    with pytest.raises(OSError, match='controlled relocation failure'):
        relocate_installation(old_root=data, runtime=tmp_path / 'runtime', data_root=data)
    assert (data / 'build/soap').is_file() and (data / 'source/model.cpp').is_file()
    assert data_bytes(data) == before


def test_mismatched_binary_does_not_move_anything(tmp_path):
    data = legacy(tmp_path)
    (data / 'build/soap').write_bytes(b'changed binary')
    with pytest.raises(ValueError, match='hash'):
        relocate_installation(old_root=data, runtime=tmp_path / 'runtime', data_root=data)
    assert (data / 'status.json').is_file() and not (tmp_path / 'runtime').exists()


@pytest.mark.parametrize('nested', [False, True])
def test_code_root_cannot_live_inside_data_root(tmp_path, nested):
    data = tmp_path / 'data'
    with pytest.raises(SoapAdapterError, match='SOAP_LAYOUT_INVALID'):
        SoapSimulator(root=data / 'runtime' if nested else data, data_root=data)
    assert not data.exists()
