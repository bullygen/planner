"""Build only from the installed PPWMS wheels and pinned editor distribution."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
from zipfile import ZipFile

import pytest

REVISION = 'a' * 40
DIGEST = 'sha256:' + 'b' * 64


@pytest.fixture
def editor(tmp_path, monkeypatch):
    root = Path(__file__).resolve().parents[3]
    spec = importlib.util.spec_from_file_location('ide_image', root / 'deploy/ppwms_ide_image.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.ROOT = tmp_path
    extension = tmp_path / 'src/app/ide_extension'
    extension.mkdir(parents=True)
    for name in ('package.json', 'LICENSE.txt', 'README.md', 'extension.cjs', 'scm.cjs'):
        shutil.copyfile(root / 'src/app/ide_extension' / name, extension / name)
    archive = tmp_path / 'build/tools/archives/editor.tar.gz'
    archive.parent.mkdir(parents=True)
    archive.write_bytes(b'editor')
    (extension / 'runtime.json').write_text(json.dumps({'url': 'https://example.test/editor.tar.gz',
        'sha256': hashlib.sha256(b'editor').hexdigest(), 'size_bytes': 6}))
    (tmp_path / 'deploy').mkdir()
    shutil.copyfile(root / 'deploy/ide.Dockerfile', tmp_path / 'deploy/ide.Dockerfile')
    wheels = tmp_path / 'wheels'
    wheels.mkdir()
    with ZipFile(wheels / 'asc_mission_planner-1.whl', 'w') as package:
        package.writestr('planner/build-source.json', json.dumps({'git_commit': REVISION}))
    (wheels / 'aps_app-1.whl').write_bytes(b'app')
    (wheels / 'key').write_text('must not enter image')
    calls = []

    def run(*args, **kwargs):
        args = list(map(str, args))
        calls.append(args)
        if 'build' in args:
            stage = Path(args[-1])
            assert (stage / 'extension/scm.cjs').is_file()
            assert (stage / 'code-server.tar.gz').read_bytes() == b'editor'
            assert (stage / 'Dockerfile').read_bytes() == (root / 'deploy/ide.Dockerfile').read_bytes()
            assert sorted(p.name for p in (stage / 'wheels').iterdir()) == ['aps_app-1.whl', 'asc_mission_planner-1.whl']
        if 'inspect' in args:
            return DIGEST
        if 'run' in args:
            return 'aps.aps-workspace'
        return ''
    monkeypatch.setattr(module, 'run', run)
    state = tmp_path / 'private'
    state.mkdir(mode=0o700)
    return module, wheels, state, archive, calls


def test_pinned_image_and_host_launcher(editor):
    module, wheels, state, archive, calls = editor
    image, python = module.prepare(wheels, state, REVISION)
    assert image.endswith('@'+DIGEST) and python.is_relative_to(state)
    assert any('venv' in args and args[0] == 'python3.12' for args in calls)
    install, = [args for args in calls if 'install' in args]
    assert '--no-index' in install and str(wheels / 'aps_app-1.whl') in install
    assert any(args[0] == str(python) and 'aps_app.launcher' in args for args in calls)
    probe, = [args for args in calls if 'run' in args]
    assert '--userns=keep-id' in probe and f'{os.getuid()}:{os.getgid()}' in probe
    assert '--network=none' in probe and image in probe and '--list-extensions' in probe
    assert not list(state.glob('ide-build-*'))


def test_bad_archive_and_revision_rejected_before_launch(editor):
    module, wheels, state, archive, calls = editor
    with pytest.raises(ValueError, match='ревизи'):
        module.prepare(wheels, state, 'b' * 40)
    archive.write_bytes(b'change')
    with pytest.raises(ValueError, match='SHA-256'):
        module.prepare(wheels, state, REVISION)
    assert not calls
    assert not list(state.iterdir())


def test_workspace_image_must_have_a_digest_and_extension(editor, monkeypatch):
    module, wheels, state, archive, calls = editor
    run = module.run
    monkeypatch.setattr(module, 'run', lambda *args, **kw: '' if 'inspect' in args else run(*args, **kw))
    with pytest.raises(ValueError, match='digest'):
        module.prepare(wheels, state, REVISION)
    monkeypatch.setattr(module, 'run', lambda *args, **kw: '' if 'run' in args else run(*args, **kw))
    with pytest.raises(ValueError, match='расширени'):
        module.prepare(wheels, state, REVISION)
    assert not any('install' in args for args in calls)
