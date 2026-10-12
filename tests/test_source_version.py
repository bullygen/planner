"""Малые Git checkout и файлы сборки; без сети, контейнеров и научных расчётов."""

import importlib.util
import json
from pathlib import Path
import shutil
import subprocess

import pytest

SPEC = importlib.util.spec_from_file_location('aps_build_source', Path(__file__).parents[1]/'scripts/build_source.py')
build_source = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(build_source)


def git(root, *arguments):
    """Git изменяет только временный fixture repository."""
    return subprocess.check_output(['git', '-C', str(root), *arguments], stderr=subprocess.DEVNULL, text=True).strip()


def small_checkout(tmp_path):
    """Один текстовый модуль; никаких зависимостей или реальной тренировки."""
    root = tmp_path/'checkout'; root.mkdir()
    module = root/'src/mission_planner/training_fixture.py'
    module.parent.mkdir(parents=True)
    module.write_text('fixture = 1\n')
    git(root, 'init')
    git(root, 'add', '.')
    git(root, '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid', 'commit', '-m', 'fixture')
    return root, module


def test_checkout_revision_dirty_state_and_declared_mismatch(tmp_path, monkeypatch):
    monkeypatch.delenv('APS_BUILD_GIT_COMMIT', raising=False)
    root, module = small_checkout(tmp_path)
    initial = build_source.build_source_metadata(root)
    assert initial['git_commit'] == git(root, 'rev-parse', 'HEAD')
    assert initial['origin'] == 'checkout' and initial['git_dirty'] is False
    module.write_text('fixture = 2\n')
    changed = build_source.build_source_metadata(root)
    assert changed['git_commit'] == initial['git_commit'] and changed['git_dirty'] is True
    assert changed['source_tree_sha256'] != initial['source_tree_sha256']
    with pytest.raises(ValueError, match='HEAD'):
        build_source.build_source_metadata(root, declared_commit='0'*40)


def test_build_argument_and_verified_source_archive_preserve_commit(tmp_path, monkeypatch):
    monkeypatch.setenv('APS_BUILD_GIT_COMMIT', 'a'*40)
    source = tmp_path/'source'
    module = source/'src/mission_planner/example.py'; module.parent.mkdir(parents=True)
    module.write_text('fixture = 1\n')
    receipt = build_source.write_build_source(source)
    assert receipt['origin'] == 'build_argument' and receipt['git_commit'] == 'a'*40
    assert receipt['git_dirty'] is None
    archive = tmp_path/'archive'
    shutil.copytree(source, archive)
    monkeypatch.delenv('APS_BUILD_GIT_COMMIT')
    recovered = build_source.write_build_source(archive)
    assert recovered['origin'] == 'source_archive' and recovered['git_commit'] == receipt['git_commit']
    (archive/'src/mission_planner/example.py').write_text('changed = True\n')
    stale = build_source.build_source_metadata(archive)
    assert stale['origin'] == 'unversioned' and stale['git_commit'] is None


def test_unversioned_folder_does_not_inherit_parent_git_or_invalid_argument(tmp_path, monkeypatch):
    monkeypatch.delenv('APS_BUILD_GIT_COMMIT', raising=False)
    root, _ = small_checkout(tmp_path)
    unrelated = root/'unrelated'; unrelated.mkdir()
    assert build_source.build_source_metadata(unrelated)['origin'] == 'unversioned'
    (unrelated/'.git').mkdir()
    assert build_source.build_source_metadata(unrelated)['origin'] == 'unversioned'
    for value in ('main', 'abc', 'g'*40, 'a'*41):
        with pytest.raises(ValueError, match='полный Git commit'):
            build_source.build_source_metadata(unrelated, declared_commit=value)


def test_runtime_uses_packaged_receipt_not_environment(tmp_path, monkeypatch):
    from mission_planner.app import source_version
    package = tmp_path/'installed/mission_planner'
    (package/'data').mkdir(parents=True)
    value = {'schema': 'aps-build-source-1.0', 'origin': 'build_argument', 'git_commit': 'a'*40, 'git_dirty': None}
    (package/'data/build-source.json').write_text(json.dumps(value))
    monkeypatch.setattr(source_version, '__file__', str(package/'app/source_version.py'))
    monkeypatch.setattr(source_version, 'files', lambda _: package)
    monkeypatch.setenv('APS_BUILD_GIT_COMMIT', 'b'*40)
    assert source_version.source_version() == value
    value['git_commit'] = 'not-a-commit'
    (package/'data/build-source.json').write_text(json.dumps(value))
    with pytest.raises(ValueError, match='SOURCE_VERSION_INVALID'):
        source_version.source_version()


def test_editable_source_reports_fresh_head_and_dirty_state(tmp_path, monkeypatch):
    from mission_planner.app import source_version
    root, module = small_checkout(tmp_path)
    monkeypatch.setattr(source_version, '__file__', str(root/'src/mission_planner/app/source_version.py'))
    first = source_version.source_version()
    assert first['origin'] == 'checkout' and first['git_dirty'] is False
    module.write_text('changed = 2\n')
    assert source_version.source_version()['git_dirty'] is True
    git(root, 'add', '.')
    git(root, '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid', 'commit', '-m', 'next')
    assert source_version.source_version()['git_commit'] != first['git_commit']
