"""Контейнерная установка и tmux supervisor: fake build, пустая очередь, малые процессы.

apt/сеть/компилятор/native/обучение не запускаются. Проверяются транзакция
публикации venv, прежний listener, сигналы и изоляция соседнего процесса.
"""

import hashlib
import importlib.util
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import threading

import pytest


def load(name):
    path = Path(__file__).resolve().parents[3] / 'deploy' / (name + '.py')
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


installer = load('container_install')
service = load('container_service')


@pytest.fixture
def fake_build(tmp_path, monkeypatch):
    root = tmp_path / 'checkout with spaces'
    manifests = root / 'external/dependency_manifests'
    manifests.mkdir(parents=True)
    (manifests / 'requirements.lock').write_text('asc-gds==0.2.0\nnumpy==2.3.3\n')
    (manifests / 'sources.lock.json').write_text('{}')
    (root / 'docs').mkdir()
    (root / 'docs/README.md').write_text('# Руководство\n')
    for book in ('planner', 'app'):
        (root / 'docs' / book).mkdir()
        (root / 'docs' / book / 'README.md').write_text('# ' + book + '\n')
    state = root / 'build/container'
    state.mkdir(parents=True)
    old = state / 'old'
    old.mkdir()
    (state / 'active').symlink_to(old)
    calls, failure = [], []

    def command(argv, *, env, capture=False):
        args = list(map(str, argv))
        calls.append((args, env.copy()))
        if failure and failure[0] in args:
            raise RuntimeError('injected build failure')
        if 'scripts/planner/dependencies.py' in args and 'wheel' in args:
            wheels = root / 'build/wheels'
            wheels.mkdir()
            path = wheels / 'asc_gds-fixture.whl'
            path.write_bytes(b'literal opaque wheel')
            (wheels / 'receipts.json').write_text(json.dumps([{'file': path.name,
                'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}]))
        if 'setup.py' in args:
            directory = Path(args[args.index('--dist-dir') + 1])
            (directory / 'asc_mission_planner-fixture.whl').write_bytes(b'literal aps wheel')
        if 'wheel' in args and str(root / 'src/app') in args:
            directory = Path(args[args.index('--wheel-dir') + 1])
            (directory / 'aps_app-fixture.whl').write_bytes(b'literal application wheel')
        if 'scripts/app/check_runtime.py' in args:
            return json.dumps({'status': 'passed', 'scientific_jobs_started': 0})
        if 'scripts/planner/dependencies.py' in args and 'soap' in args:
            return json.dumps({'state': 'AWAITING_INPUTS' if '--prepare-only' in args else 'READY'})
        return 'fixture-version\n' if capture else None

    monkeypatch.setattr(installer, 'REPOSITORY', root)
    monkeypatch.setattr(installer, 'command', command)
    return root, state, old, calls, failure


@pytest.mark.parametrize('soap', [True, False])
def test_install_publishes_only_complete_environment_and_preserves_data(fake_build, soap):
    root, state, old, calls, _ = fake_build
    data = root / 'data'
    data.mkdir()
    (data / 'saved-project').write_text('keep')
    receipt = installer.install(state, data, soap=soap, build_jobs=3)
    active = (state / 'active').resolve()
    assert active != old and old.is_dir() and (data / 'saved-project').read_text() == 'keep'
    assert json.loads((active / 'installation.json').read_text()) == receipt
    assert receipt['data_root'] == str(data) and receipt['soap'] == soap
    assert receipt['documentation'] == {'format': 'markdown', 'path': str(active / 'docs')}
    assert (active / 'docs/README.md').read_text() == '# Руководство\n'
    for book in ('planner', 'app'):
        assert (active / 'docs' / book / 'README.md').read_text() == '# ' + book + '\n'
    args = [c[0] for c in calls]
    assert not any('podman' in a or 'systemctl' in a or 'pytest' in a for a in args)
    assert not any('scripts/build_docs.py' in a or any('requirements-docs' in argument for argument in a) for a in args)
    assert any(a[1:] == ['scripts/app/build_image_web.py', '--manual', str(active / 'manual')] for a in args)
    assert any('scripts/app/check_runtime.py' in a and a[-2:] == ['--docs-root', str(active / 'manual')] for a in args)
    assert any('3.12.12' in a and 'install' in a for a in args)
    assert any('--managed-python' in a for a in args)
    assert any('-I' in a and 'scripts/app/check_runtime.py' in a for a in args)
    assert ('asc-gds' not in (active / 'requirements-pypi.lock').read_text())
    assert 'numpy==2.3.3' in (active / 'requirements-pypi.lock').read_text()
    assert all(env['CMAKE_BUILD_PARALLEL_LEVEL'] == '3' for _, env in calls)
    toolchain = next(i for i, a in enumerate(args)
                     if str(root / 'external/dependency_manifests/requirements-container-build.lock') in a)
    build = next(i for i, a in enumerate(args) if 'scripts/planner/dependencies.py' in a and 'wheel' in a)
    assert toolchain < build
    assert Path(calls[build][1]['PATH'].split(os.pathsep)[0]) == active / 'venv/bin'
    native = [a for a in args if 'scripts/planner/dependencies.py' in a and 'soap' in a]
    assert bool(native) == soap
    assert not any('verify-assets' in a for a in args)
    if soap:
        check = next(i for i, a in enumerate(args) if 'scripts/app/check_runtime.py' in a)
        native_index = next(i for i, a in enumerate(args) if 'soap' in a)
        assert build < check < native_index
        assert '--prepare-only' in native[0]
        assert receipt['soap_status']['state'] == 'AWAITING_INPUTS'


@pytest.mark.parametrize('failed_step', ['wheel', 'scripts/app/check_runtime.py', 'soap', 'dpkg-query'])
def test_install_failure_does_not_activate_partial_environment(fake_build, failed_step):
    root, state, old, _, failure = fake_build
    failure.append(failed_step)
    with pytest.raises(RuntimeError, match='injected'):
        installer.install(state, root / 'data')
    assert (state / 'active').resolve() == old


def test_finalize_uses_installed_environment_and_saved_data_without_reinstalling(fake_build, monkeypatch):
    root, state, _, calls, _ = fake_build
    data = root / 'persistent data'
    installer.install(state, data)
    calls.clear()
    monkeypatch.setenv('APS_DATA_ROOT', '/wrong/data')
    monkeypatch.setenv('PYTHONPATH', '/old/source')
    monkeypatch.setenv('MISSION_PLANNER_SOAP_ROOT', '/wrong/soap')
    status = installer.finalize_soap(state)
    assert status['state'] == 'READY'
    assert len(calls) == 1
    args, env = calls[0]
    active = (state / 'active').resolve()
    assert args == [str(active / 'venv/bin/python'), 'scripts/planner/dependencies.py', 'soap', '--data-root', str(data)]
    assert 'PYTHONPATH' not in env
    assert env['MISSION_PLANNER_SOAP_ROOT'] == str(installer.REPOSITORY / 'external/spacecraft/soap_runtime')
    assert env['MISSION_PLANNER_DATA'] == str(data)
    assert json.loads((active / 'installation.json').read_text())['soap_status'] == status


def test_failed_finalize_preserves_receipt_and_active_environment(fake_build):
    root, state, _, _, failure = fake_build
    installer.install(state, root / 'data')
    active = (state / 'active').resolve()
    receipt = (active / 'installation.json').read_bytes()
    failure.append('soap')
    with pytest.raises(RuntimeError, match='injected'):
        installer.finalize_soap(state)
    assert (state / 'active').resolve() == active
    assert (active / 'installation.json').read_bytes() == receipt


def test_finalize_rejects_install_without_soap(fake_build):
    root, state, _, calls, _ = fake_build
    installer.install(state, root / 'data', soap=False)
    calls.clear()
    with pytest.raises(RuntimeError, match='without-soap'):
        installer.finalize_soap(state)
    assert not calls


def test_bad_gds_wheel_is_rejected_before_pypi_install(fake_build, monkeypatch):
    root, state, old, _, _ = fake_build
    original = installer.command

    def changed(argv, **kwargs):
        result = original(argv, **kwargs)
        if 'scripts/planner/dependencies.py' in argv and 'wheel' in argv:
            (root / 'build/wheels/asc_gds-fixture.whl').write_bytes(b'changed')
        return result

    monkeypatch.setattr(installer, 'command', changed)
    with pytest.raises(RuntimeError, match='SHA256'):
        installer.install(state, root / 'data')
    assert (state / 'active').resolve() == old


def test_occupied_port_keeps_existing_listener_alive():
    with socket.socket() as existing:
        existing.bind(('127.0.0.1', 0))
        existing.listen()
        port = existing.getsockname()[1]
        with pytest.raises(RuntimeError, match='Не удалось открыть'):
            service.check_port('127.0.0.1', port)
        with socket.create_connection(('127.0.0.1', port), timeout=1):
            accepted, _ = existing.accept()
            accepted.close()


def test_all_roles_use_same_installed_python_data_and_no_proxy_trust(tmp_path, monkeypatch):
    monkeypatch.setenv('MISSION_PLANNER_RESOURCE_CAPS', '{"old": "quadlet"}')
    monkeypatch.setenv('MISSION_PLANNER_SOAP_ROOT', '/old/hidden/soap')
    env = service.service_environment(tmp_path, tmp_path / 'docs', '193.232.4.137', 'test-id')
    assert env['MISSION_PLANNER_ALLOWED_HOSTS'].split(',')[0] == '193.232.4.137'
    assert env['MISSION_PLANNER_AUTH_MODE'] == 'none'
    assert env['ALLOW_INSECURE_LAN'] == 'true' and env[service.MARKER] == 'test-id'
    assert 'MISSION_PLANNER_RESOURCE_CAPS' not in env
    assert env['MISSION_PLANNER_SOAP_ROOT'] == str(Path(service.__file__).resolve().parents[1] / 'external/spacecraft/soap_runtime')
    commands = service.role_commands('/fixed/venv/bin/python', tmp_path, '0.0.0.0', 8080)
    assert commands['web'][-2:] == ['--proxy-trusted-ips', '']
    assert commands['web'][commands['web'].index('--port') + 1] == '8080'
    for kind in ('worker', 'trainer'):
        assert commands[kind][-3:] == ['worker', '--kind', kind]
    assert all(args[:3] == ['/fixed/venv/bin/python', '-I', '-m'] and str(tmp_path) in args for args in commands.values())



SLEEP = 'import time; time.sleep(30)'


@pytest.fixture
def process_environment(tmp_path):
    env = dict(os.environ)
    env[service.MARKER] = 'test-container-' + tmp_path.name
    commands = {role: [sys.executable, '-I', '-c', SLEEP] for role in service.ROLES}
    return env, commands


def test_term_stops_owned_roles_and_keeps_neighbour(tmp_path, monkeypatch, process_environment, capsys):
    env, commands = process_environment
    neighbour = subprocess.Popen([sys.executable, '-I', '-c', SLEEP], env=dict(os.environ))
    timers = []

    def healthy(*args):
        timer = threading.Timer(.2, lambda: os.kill(os.getpid(), signal.SIGTERM))
        timer.start()
        timers.append(timer)
        return True

    monkeypatch.setattr(service, 'health', healthy)
    try:
        service.supervise(commands, env, tmp_path, host='0.0.0.0', port=8080,
                          public_host='193.232.4.137', public_port=8080, shutdown_timeout=.2)
        assert neighbour.poll() is None
        assert not service.marked_processes(env[service.MARKER])
        assert 'http://193.232.4.137:8080' in capsys.readouterr().out
    finally:
        for timer in timers:
            timer.join()
        neighbour.terminate()
        neighbour.wait(timeout=2)


def test_dead_role_cleans_remaining_children(tmp_path, monkeypatch, process_environment):
    env, commands = process_environment
    commands['worker'] = [sys.executable, '-I', '-c', 'raise SystemExit(7)']
    monkeypatch.setattr(service, 'health', lambda *_: False)
    with pytest.raises(RuntimeError, match='worker.*exit=7'):
        service.supervise(commands, env, tmp_path, host='127.0.0.1', port=8080,
                          public_host='193.232.4.137', public_port=8080, shutdown_timeout=.2)
    assert not service.marked_processes(env[service.MARKER])


def test_health_timeout_cleans_all_roles(tmp_path, monkeypatch, process_environment):
    env, commands = process_environment
    monkeypatch.setattr(service, 'health', lambda *_: False)
    with pytest.raises(RuntimeError, match='не прошёл health'):
        service.supervise(commands, env, tmp_path, host='127.0.0.1', port=8080,
                          public_host='193.232.4.137', public_port=8080,
                          startup_timeout=.1, shutdown_timeout=.2)
    assert not service.marked_processes(env[service.MARKER])


def test_failed_process_start_cleans_prior_role(tmp_path, monkeypatch, process_environment):
    env, commands = process_environment
    commands['worker'] = ['/no/such/planner-command']
    with pytest.raises(FileNotFoundError):
        service.supervise(commands, env, tmp_path, host='127.0.0.1', port=8080,
                          public_host='193.232.4.137', public_port=8080, shutdown_timeout=.2)
    assert not service.marked_processes(env[service.MARKER])


@pytest.mark.parametrize('value', ['0', '65536', '-1'])
def test_invalid_port(value):
    with pytest.raises(service.argparse.ArgumentTypeError):
        service.validate_port(value)


def test_scripts_parse_and_help_without_installing_or_starting():
    root = Path(__file__).resolve().parents[3]
    for filename in ('container-install.sh', 'container-start.sh'):
        subprocess.run(['bash', '-n', str(root / 'deploy' / filename)], check=True)
    result = subprocess.run(['bash', str(root / 'deploy/container-install.sh'), '--help'],
                            check=True, capture_output=True, text=True)
    assert '--without-soap' in result.stdout
    assert '--finalize-soap' in result.stdout
