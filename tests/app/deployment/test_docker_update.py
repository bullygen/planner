import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest


ROOT = Path(__file__).resolve().parents[3]


def git(repo, *args):
    return subprocess.check_output(['git', '-C', repo, *args], text=True).strip()


@pytest.fixture
def release(tmp_path, monkeypatch):
    path = ROOT / 'deploy/container_update.py'
    spec = importlib.util.spec_from_file_location('container_update', path)
    updater = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(updater)
    upstream = tmp_path / 'upstream'
    upstream.mkdir()
    git(upstream, 'init', '-b', 'main')
    git(upstream, 'config', 'user.name', 'test')
    git(upstream, 'config', 'user.email', 'test@example.org')
    (upstream / 'code').write_text('v1')
    git(upstream, 'add', '.')
    git(upstream, 'commit', '-m', 'v1')
    repo = tmp_path / 'container'
    git(tmp_path, 'clone', '--depth=1', upstream.as_uri(), str(repo))
    (upstream / 'code').write_text('v2')
    git(upstream, 'commit', '-am', 'v2')
    commit = git(upstream, 'rev-parse', 'HEAD')
    bundle = tmp_path / 'main.bundle'
    git(upstream, 'bundle', 'create', str(bundle), 'refs/heads/main')
    state = repo / 'build/container'
    (state / 'active').mkdir(parents=True)
    saved = repo / 'build/aps/project'
    saved.parent.mkdir()
    saved.write_text('saved')
    monkeypatch.delenv('APS_CONTAINER_STATE', raising=False)
    events = []
    monkeypatch.setattr(updater, 'stop_service', lambda *args: events.append('stop'))
    monkeypatch.setattr(updater, 'start_service', lambda *args: events.append('start'))
    return updater, repo, state, bundle, commit, saved, events


def test_update_fast_forwards_and_starts_installed_commit(release):
    updater, repo, state, bundle, commit, saved, events = release
    installer = repo / 'deploy/container-install.sh'
    installer.parent.mkdir()
    installer.write_text(
        'set -eu\n'
        'test "$1" = --with-science\n'
        'echo "{\\"source_commit\\": \\"$(git rev-parse HEAD)\\"}" > build/container/active/installation.json\n'
    )
    updater.update(repo, bundle, commit, 8080)
    assert events == ['stop', 'start']
    assert git(repo, 'rev-parse', 'HEAD') == commit
    assert git(repo, 'rev-parse', 'origin/main') == commit
    assert json.loads((state / 'active/installation.json').read_text())['source_commit'] == commit
    assert saved.read_text() == 'saved'


def test_local_edit_aborts_before_stopping_service(release):
    updater, repo, _, bundle, commit, saved, events = release
    (repo / 'code').write_text('local edit')
    with pytest.raises(RuntimeError):
        updater.update(repo, bundle, commit, 8080)
    assert events == []
    assert (repo / 'code').read_text() == 'local edit'
    assert saved.read_text() == 'saved'


def test_failed_build_does_not_start_or_overwrite_data(release):
    updater, repo, _, bundle, commit, saved, events = release
    installer = repo / 'deploy/container-install.sh'
    installer.parent.mkdir()
    installer.write_text('exit 12\n')
    with pytest.raises(subprocess.CalledProcessError):
        updater.update(repo, bundle, commit, 8080)
    assert events == ['stop']
    assert saved.read_text() == 'saved'


def test_divergent_container_commit_is_preserved(release):
    updater, repo, _, bundle, commit, saved, events = release
    (repo / 'code').write_text('local commit')
    git(repo, '-c', 'user.name=test', '-c', 'user.email=test@example.org', 'commit', '-am', 'local')
    local = git(repo, 'rev-parse', 'HEAD')
    with pytest.raises(subprocess.CalledProcessError):
        updater.update(repo, bundle, commit, 8080)
    assert git(repo, 'rev-parse', 'HEAD') == local
    assert saved.read_text() == 'saved'
    assert events == []


def test_old_receipt_after_build_is_not_started(release):
    updater, repo, state, bundle, commit, _, events = release
    (state / 'active/installation.json').write_text('{}')
    installer = repo / 'deploy/container-install.sh'
    installer.parent.mkdir()
    installer.write_text('exit 0\n')
    with pytest.raises(RuntimeError, match='Git-коммит'):
        updater.update(repo, bundle, commit, 8080)
    assert events == ['stop']


@pytest.mark.parametrize('previous', ['legacy', 'current', 'local-edit'])
def test_ppwms_start_updates_changed_checkout_and_preserves_service_arguments(tmp_path, previous):
    repo = tmp_path / 'repository'
    deploy = repo / 'deploy'
    deploy.mkdir(parents=True)
    shutil.copy(ROOT / 'deploy/container-start.sh', deploy)
    state = tmp_path / 'runtime'
    active = state / 'active'
    python = active / 'venv/bin/python'
    python.parent.mkdir(parents=True)
    python.symlink_to(sys.executable)
    (deploy / 'container_service.py').write_text('import sys\nprint("SERVICE", *sys.argv[1:])\n')
    (deploy / 'container-install.sh').write_text(
        'set -eu\ntest "$1" = --with-science\necho BUILD\n'
        'printf \'{"science": true, "source_commit": "%s"}\\n\' "$(git rev-parse HEAD)" '
        '> "$APS_CONTAINER_STATE/active/installation.json"\n'
    )
    git(repo, 'init', '-b', 'main')
    git(repo, 'add', '.')
    git(repo, '-c', 'user.name=test', '-c', 'user.email=test@example.org', 'commit', '-m', 'service')
    commit = git(repo, 'rev-parse', 'HEAD')
    receipt = {'source_commit': commit, 'science': True} if previous == 'current' else {}
    (active / 'installation.json').write_text(json.dumps(receipt))
    if previous == 'local-edit':
        (deploy / 'container_service.py').write_text('print("local edit")\n')
    result = subprocess.run(
        ['bash', deploy / 'container-start.sh', '--update', '--public-host', '192.0.2.1'],
        cwd=repo, env={**os.environ, 'APS_CONTAINER_STATE': str(state)}, text=True, capture_output=True,
    )
    if previous == 'local-edit':
        assert result.returncode != 0
        assert 'BUILD' not in result.stdout
        assert 'локальные изменения' in result.stderr
    else:
        result.check_returncode()
        assert ('BUILD' in result.stdout) == (previous == 'legacy')
        assert f'SERVICE --state-root {state} --public-host 192.0.2.1' in result.stdout
