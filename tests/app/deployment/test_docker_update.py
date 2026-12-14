import importlib.util
from itertools import count
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest


ROOT = Path(__file__).resolve().parents[3]


def git(repo, *args):
    return subprocess.check_output(['git', '-C', repo, *args], text=True).strip()


@pytest.fixture
def release(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location('container_update', ROOT / 'deploy/container/container_update.py')
    updater = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(updater)
    upstream = tmp_path / 'upstream'
    deploy = upstream / 'deploy'
    deploy.mkdir(parents=True)
    git(upstream, 'init', '-b', 'main')
    git(upstream, 'config', 'user.name', 'test')
    git(upstream, 'config', 'user.email', 'test@example.org')
    (upstream / 'code').write_text('v1')
    start = deploy / 'container-start.sh'
    start.write_text('exit 42\n')
    git(upstream, 'add', '.')
    git(upstream, 'commit', '-m', 'v1')
    repo = tmp_path / 'container'
    git(tmp_path, 'clone', '--depth=1', upstream.as_uri(), str(repo))
    (upstream / 'code').write_text('v2')
    start.write_text(
        'set -eu\n'
        'test "$*" = "--update --public-host 127.0.0.1 --public-port 8170"\n'
        'echo start >> "$TRACE"\n'
        'test ! -e "$APS_CONTAINER_STATE/fail" || exit 12\n'
        'test ! -e "$APS_CONTAINER_STATE/slow-build" || sleep .3\n'
        'test -e "$APS_CONTAINER_STATE/skip-receipt" || '
        'printf \'{"science": true, "source_commit":"%s"}\\n\' "$(git rev-parse HEAD)" '
        '> "$APS_CONTAINER_STATE/active/installation.json"\n'
        'echo $$ > "$APS_CONTAINER_STATE/probe-pid"\n'
        'if test -e "$APS_CONTAINER_STATE/changed-banner"; then echo READY; exec sleep 1; fi\n'
        'echo "Планировщик запущен в контейнере."\n'
        'exec sleep 30\n'
    )
    git(upstream, 'commit', '-am', 'v2')
    state = repo / 'build/container'
    (state / 'active').mkdir(parents=True)
    (state / 'active/installation.json').write_text('{}')
    saved = repo / 'build/aps/project'
    saved.parent.mkdir()
    saved.write_text('saved')
    log = tmp_path / 'events'
    ssh = tmp_path / 'fixture-ssh'
    ssh.write_text('#!/bin/sh\nset -eu\necho pull >> "$TRACE"\n'
                   'test "$1" = git@fixture\ntest ! -e "$APS_CONTAINER_STATE/reject-key"\n'
                   'exec git-upload-pack "$FIXTURE_ORIGIN"\n')
    ssh.chmod(0o755)
    git(repo, 'remote', 'set-url', 'origin', 'git@fixture:aps.git')
    git(repo, 'config', 'core.sshCommand', str(ssh))
    git(repo, 'config', 'ssh.variant', 'simple')
    monkeypatch.setenv('APS_CONTAINER_STATE', str(state))
    monkeypatch.setenv('TRACE', str(log))
    monkeypatch.setenv('FIXTURE_ORIGIN', str(upstream))

    def stop(*args):
        with log.open('a') as stream:
            stream.write('stop\n')

    monkeypatch.setattr(updater, 'stop_service', stop)
    try:
        yield updater, repo, upstream, state, saved, log
    finally:
        pid = state / 'probe-pid'
        if pid.exists():
            import psutil
            try:
                process = psutil.Process(int(pid.read_text()))
                if process.cwd() == str(repo):
                    process.terminate()
                    process.wait(timeout=3)
            except (psutil.NoSuchProcess, psutil.ZombieProcess):
                pass


def test_update_pulls_from_container_after_stop_and_runs_new_start(release, monkeypatch, capsys):
    updater, repo, upstream, state, saved, log = release
    receipt = state / 'active/installation.json'
    commit = git(upstream, 'rev-parse', 'HEAD')
    (state / 'slow-build').touch()
    # The first poll may occur after a long --update build.
    clock = count(step=120)
    monkeypatch.setattr(updater, 'time', SimpleNamespace(monotonic=lambda: next(clock), sleep=time.sleep))
    updater.update(repo, 8170)
    assert log.read_text().splitlines() == ['stop', 'pull', 'start']
    assert git(repo, 'rev-parse', 'HEAD') == git(repo, 'rev-parse', 'FETCH_HEAD') == commit
    assert json.loads(receipt.read_text())['source_commit'] == commit
    assert saved.read_text() == 'saved'
    lines = capsys.readouterr().out.splitlines()
    assert any(commit in line and str(state / 'logs/update-start.log') in line for line in lines[:-1])
    assert commit in lines[-1] and 'http://127.0.0.1:8170/workbench/' in lines[-1]


def test_local_edit_aborts_before_stopping_service(release):
    updater, repo, _, _, saved, log = release
    (repo / 'code').write_text('local edit')
    with pytest.raises(RuntimeError):
        updater.update(repo, 8170)
    assert not log.exists()
    assert (repo / 'code').read_text() == 'local edit' and saved.read_text() == 'saved'


@pytest.mark.parametrize('failure', ['diverged', 'ahead', 'reject-key', 'ignored-file'])
def test_failed_pull_keeps_changes_and_reports_stopped_service(release, failure):
    updater, repo, upstream, state, saved, log = release
    if failure == 'reject-key':
        (state / 'reject-key').touch()
    elif failure == 'ignored-file':
        (upstream / 'workspace').write_text('published')
        git(upstream, 'add', 'workspace')
        git(upstream, 'commit', '-m', 'new path')
        (repo / '.git/info/exclude').write_text('workspace\n')
        (repo / 'workspace').write_text('local')
    else:
        if failure == 'ahead':
            git(upstream, 'reset', '--hard', 'HEAD^')
        (repo / 'code').write_text('local commit')
        git(repo, '-c', 'user.name=test', '-c', 'user.email=test@example.org', 'commit', '-am', 'local')
    local = git(repo, 'rev-parse', 'HEAD')
    with pytest.raises(RuntimeError, match='остановлен'):
        updater.update(repo, 8170)
    assert git(repo, 'rev-parse', 'HEAD') == local and saved.read_text() == 'saved'
    if failure == 'ignored-file':
        assert (repo / 'workspace').read_text() == 'local'
    assert log.read_text().splitlines() == ['stop', 'pull']


@pytest.mark.parametrize('marker', ['fail', 'skip-receipt'])
def test_new_start_failure_cannot_report_success(release, marker):
    updater, repo, upstream, state, saved, log = release
    (state / marker).touch()
    with pytest.raises(RuntimeError):
        updater.update(repo, 8170)
    assert git(repo, 'rev-parse', 'HEAD') == git(upstream, 'rev-parse', 'HEAD')
    assert log.read_text().splitlines() == ['stop', 'pull', 'start'] and saved.read_text() == 'saved'


def test_changed_ready_message_has_a_bounded_wait_after_activation(release, monkeypatch):
    updater, repo, upstream, state, _, _ = release
    (state / 'changed-banner').touch()
    monkeypatch.setattr(updater, 'STARTUP_SECONDS', .1, raising=False)
    with pytest.raises(RuntimeError, match='готовность'):
        updater.update(repo, 8170)
    assert json.loads((state / 'active/installation.json').read_text())['source_commit'] == git(upstream, 'rev-parse', 'HEAD')


@pytest.mark.parametrize("engine", ["docker", "podman"])
def test_host_helper_uses_only_existing_container_from_an_unrelated_directory(tmp_path, engine):
    commands = tmp_path / 'commands'
    commands.mkdir()
    fake = commands / engine
    fake.write_text(
        '#!/bin/sh\nset -eu\nprintf "%s\\n" "$*" >>"$TRACE"\n'
        'if [ "$1 $2" = "--context default" ]; then shift 2; fi\n'
        'case "$1" in\n'
        ' info|start) :;;\n'
        ' inspect) echo container-id;;\n'
        ' port) echo 127.0.0.1:8170;;\n'
        ' exec) if [ "$5" = git ]; then echo git@fixture:aps.git; exit; fi; test "$*" = "exec -w /opt/aps container-id bash deploy/container-update.sh 8170";;\n'
        ' *) exit 20;;\nesac\n'
    )
    fake.chmod(0o755)
    curl = commands / 'curl'
    curl.write_text('#!/bin/sh\nprintf \'{"service":"mission-planner","status":"ok"}\\n\'\n')
    curl.chmod(0o755)
    for name in ('awk', 'tr'):
        (commands / name).symlink_to(shutil.which(name))
    trace = tmp_path / 'calls'
    subprocess.run(['/bin/bash', ROOT / 'deploy/host/container.sh', engine, 'update', 'demo'], cwd=tmp_path, check=True,
                   env={**os.environ, 'TRACE': str(trace), 'PATH': str(commands)})
    assert 'exec -w /opt/aps container-id bash deploy/container-update.sh 8170' in trace.read_text()


@pytest.mark.parametrize('previous', ['legacy', 'current', 'local-edit'])
def test_ppwms_start_updates_changed_checkout_and_preserves_service_arguments(tmp_path, previous):
    repo = tmp_path / 'repository'
    deploy = repo / 'deploy'
    deploy.mkdir(parents=True)
    (deploy / 'container').mkdir()
    shutil.copy(ROOT / 'deploy/container-start.sh', deploy)
    state = tmp_path / 'runtime'
    active = state / 'active'
    python = active / 'venv/bin/python'
    python.parent.mkdir(parents=True)
    python.symlink_to(sys.executable)
    (deploy / 'container/container_service.py').write_text('import sys\nprint("SERVICE", *sys.argv[1:])\n')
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
        (deploy / 'container/container_service.py').write_text('print("local edit")\n')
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


def run_stop(repo, state):
    return subprocess.run(['bash', str(repo / 'deploy/container-stop.sh')], cwd=repo.parent,
                          env={**os.environ, 'APS_CONTAINER_STATE':str(state)},
                          text=True, capture_output=True, timeout=6)


def test_container_stop_before_install_and_while_first_install_holds_lock(tmp_path):
    import fcntl

    state = tmp_path / 'new installation'
    missing = run_stop(ROOT, state)
    assert missing.returncode == 0 and not state.exists()
    state.mkdir()
    with (state / 'service.lock').open('w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        occupied = run_stop(ROOT, state)
        assert occupied.returncode != 0 and 'занят' in occupied.stderr.lower()
    assert run_stop(ROOT, state).returncode == 0


def test_container_stop_declines_during_pull_when_service_lock_is_free(tmp_path):
    import fcntl

    state = tmp_path / 'state'
    state.mkdir()
    (state / 'service.lock').touch()
    with (state / 'docker-update.lock').open('a') as update:
        fcntl.flock(update, fcntl.LOCK_EX)
        busy = run_stop(ROOT, state)
        assert busy.returncode != 0 and 'обновлен' in busy.stderr.lower()
    assert run_stop(ROOT, state).returncode == 0


def test_container_stop_ignores_matching_command_without_service_lock(tmp_path):
    import fcntl

    repo = tmp_path / 'checkout'
    shutil.copytree(ROOT / 'deploy', repo / 'deploy', ignore=shutil.ignore_patterns('__pycache__'))
    script = repo / 'deploy/container/container_service.py'
    script.write_text('import time\ntime.sleep(25)\n')
    state = tmp_path / 'state'
    (state / 'active/venv/bin').mkdir(parents=True)
    (state / 'active/venv/bin/python').symlink_to(sys.executable)
    other = subprocess.Popen([sys.executable, '-I', str(script), '--state-root', str(state)])
    try:
        with (state / 'service.lock').open('w') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            occupied = run_stop(repo, state)
            assert occupied.returncode != 0 and 'занят' in occupied.stderr.lower()
            assert other.poll() is None
    finally:
        other.terminate()
        other.wait(timeout=3)


@pytest.mark.parametrize("old_layout", [False, True])
def test_container_stop_waits_for_owned_supervisor_and_its_roles(tmp_path, old_layout):
    import socket
    import venv
    import psutil

    repo = tmp_path / 'checkout'
    shutil.copytree(ROOT / 'deploy', repo / 'deploy', ignore=shutil.ignore_patterns('__pycache__'))
    state = tmp_path / 'runtime'
    active = state / 'active'
    venv.EnvBuilder().create(active / 'venv')
    site, = (active / 'venv/lib').glob('python*/site-packages')
    (site / 'test-psutil.pth').write_text(str(Path(psutil.__file__).resolve().parents[1]) + '\n')
    cli = site / 'aps_app/adapters/cli.py'
    cli.parent.mkdir(parents=True)
    cli.write_text('import os,time\nprint(os.getpid(), flush=True)\ntime.sleep(25)\n')
    data = tmp_path / 'data'
    data.mkdir()
    project = data / 'saved-project'
    project.write_text('keep')
    (active / 'installation.json').write_text(json.dumps({
        'schema':'aps-container-install-1.0','data_root':str(data),'runtime':{'status':'passed'}}))
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    command = ['bash', str(repo / 'deploy/container-start.sh'), '--host', '127.0.0.1',
               '--port', str(port), '--shutdown-timeout', '1']
    if old_layout:
        legacy = repo / 'deploy/container_service.py'
        legacy.symlink_to('container/container_service.py')
        command[:2] = [str(active / 'venv/bin/python'), '-I', str(legacy), '--state-root', str(state)]
    service = subprocess.Popen(command, env={**os.environ, 'APS_CONTAINER_STATE':str(state)})
    try:
        logs = [state / 'logs' / (role + '.log') for role in ('web','worker','trainer')]
        deadline = time.monotonic() + 6
        while not all(path.exists() and path.read_text().strip() for path in logs):
            assert service.poll() is None and time.monotonic() < deadline
            time.sleep(.025)
        roles = [psutil.Process(int(path.read_text().strip())) for path in logs]
        if old_layout:
            legacy.unlink()  # Git has moved the supervisor while the previous release is still running.
        result = run_stop(repo, state.relative_to(repo.parent))
        assert result.returncode == 0, result.stderr
        assert service.wait(timeout=3) == 0 and all(not role.is_running() for role in roles)
        assert run_stop(repo, state).returncode == 0 and project.read_text() == 'keep'
    finally:
        if service.poll() is None:
            service.terminate()
            service.wait(timeout=5)


def test_start_without_active_runtime_reports_missing_python_and_full_install(tmp_path):
    state = tmp_path / 'empty runtime'
    result = subprocess.run(['bash', str(ROOT / 'deploy/container-start.sh')], cwd=tmp_path,
                            env={**os.environ, 'APS_CONTAINER_STATE':str(state)}, text=True, capture_output=True)
    assert result.returncode == 2 and str(state / 'active/venv/bin/python') in result.stderr
    assert 'bash deploy/container-install.sh --with-science' in result.stderr


def test_standalone_update_pulls_local_bundle_without_git_credentials(release):
    updater, repo, upstream, state, saved, log = release
    bundle = repo / '.git/aps-source.bundle'
    git(upstream, 'bundle', 'create', str(bundle), 'refs/heads/main')
    git(repo, 'remote', 'set-url', 'origin', str(bundle))
    updater.update(repo, 8170)
    assert log.read_text().splitlines() == ['stop', 'start']
    assert git(repo, 'rev-parse', 'HEAD') == git(upstream, 'rev-parse', 'HEAD')
    assert saved.read_text() == 'saved'


def test_standalone_update_rejects_an_unrelated_local_checkout_before_stop(release):
    updater, repo, upstream, state, saved, log = release
    git(repo, 'remote', 'set-url', 'origin', str(upstream))
    with pytest.raises(RuntimeError, match='origin'):
        updater.update(repo, 8170)
    assert not log.exists() and saved.read_text() == 'saved'


def test_standalone_update_requires_a_fresh_bundle_before_stop(release):
    updater, repo, upstream, state, saved, log = release
    git(repo, 'remote', 'set-url', 'origin', str(repo / '.git/aps-source.bundle'))
    with pytest.raises(RuntimeError, match='deploy/host/container.sh'):
        updater.update(repo, 8170)
    assert not log.exists() and saved.read_text() == 'saved'
