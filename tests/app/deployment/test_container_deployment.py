"""Контейнерная установка и tmux supervisor: fake build, пустая очередь, малые процессы.

apt/сеть/компилятор/native/обучение не запускаются. Проверяются транзакция
публикации venv, прежний listener, сигналы и изоляция соседнего процесса.
"""

import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import sys
import threading
import zipfile

import pytest


def load(name):
    path = Path(__file__).resolve().parents[3] / 'deploy/container' / (name + '.py')
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


installer = load('container_install')
service = load('container_service')


@pytest.mark.parametrize('script,args,status,code', [
    ('container-install', ['--invalid'], 2, 'CONTAINER_INSTALL_OPTIONS'),
    ('container-start', [], 2, 'CONTAINER_RUNTIME_MISSING'),
    ('container-stop', ['--invalid'], 2, 'CONTAINER_STOP_ARGUMENTS'),
    ('container-update', [], 1, 'CONTAINER_RUNTIME_MISSING'),
    ('host/container', [], 2, 'CONTAINER_HOST_ARGUMENTS'),
])
def test_container_command_explains_rejection_before_changes(tmp_path, script, args, status, code):
    command = Path(__file__).resolve().parents[3] / 'deploy' / (script + '.sh')
    result = subprocess.run(['bash', command, *args], cwd=tmp_path, capture_output=True, text=True,
                            env=dict(os.environ, APS_CONTAINER_STATE=str(tmp_path)))
    assert result.returncode == status and not list(tmp_path.iterdir())
    name, reason = result.stderr.strip().split(': ', 1)
    assert name[:4].isdigit() and name[4:] == '_' + code and reason


@pytest.fixture
def fake_build(tmp_path, monkeypatch):
    root = tmp_path / 'checkout with spaces'
    manifests = root / 'external/dependency_manifests'
    manifests.mkdir(parents=True)
    (manifests / 'requirements.lock').write_text('asc-gds==0.2.0\nnumpy==2.3.3\n')
    (manifests / 'sources.lock.json').write_text('{}')
    (root / 'docs').mkdir()
    (root / 'docs/README.md').write_text('# Руководство\n')
    checkout = Path(__file__).resolve().parents[3]
    soap_package = root / 'external/spacecraft/soap_adapter'
    (soap_package / 'src/soap_adapter').mkdir(parents=True)
    (soap_package / 'src/soap_adapter/__init__.py').write_text('')
    plugin = root / 'external/learning/decision_transformer'
    plugin.mkdir(parents=True)
    (plugin / 'aps_decision_transformer.py').write_text('')
    (plugin / 'requirements-extra.lock').write_text('')
    for package in (soap_package, plugin):
        manifest = package.relative_to(root) / 'pyproject.toml'
        shutil.copy2(checkout / manifest, root / manifest)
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
        if 'scripts/app/build_consumer.py' in args:
            directory = Path(args[args.index('--output') + 1]) / 'wheels'
            (directory / 'aps_app-fixture.whl').write_bytes(b'literal application wheel')
        if '--wheel-dir' in args and Path(args[-1]).name == 'decision_transformer':
            directory = Path(args[args.index('--wheel-dir') + 1])
            (directory / 'asc_aps_decision_transformer-fixture.whl').write_bytes(b'literal provider wheel')
        if 'scripts/app/check_runtime.py' in args:
            return json.dumps({'status': 'passed', 'scientific_jobs_started': 0,
                               'planner_source': {'git_commit': 'a' * 40}})
        if args[:2] == ['git', 'rev-parse']:
            return 'a' * 40 + '\n'
        if 'ariadna-wheel' in args or 'soap-adapter-wheel' in args:
            prefix, receipt = (('asc_ariadna_runtime', 'ariadna') if 'ariadna-wheel' in args
                               else ('asc_soap_adapter', 'soap-adapter'))
            path = root / f'build/wheels/{prefix}-fixture.whl'
            path.write_bytes(b'current provider wheel')
            path.with_name(receipt + '-receipt.json').write_text(json.dumps({
                'file': path.name, 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}))
        if 'scripts/planner/dependencies.py' in args and 'soap' in args:
            return json.dumps({'state': 'AWAITING_INPUTS' if '--prepare-only' in args else 'READY',
                               'active': {'certified': '--prepare-only' not in args}})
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
    private = ('personal', 'agents', 'app/sources/project', 'planner/sources/articles')
    for folder in private:
        (root / 'docs' / folder).mkdir(parents=True)
        (root / 'docs' / folder / 'private.md').write_text('local only')
    receipt = installer.install(state, data, soap=soap, build_jobs=3, science=False)
    active = (state / 'active').resolve()
    assert active != old and old.is_dir() and (data / 'saved-project').read_text() == 'keep'
    assert json.loads((active / 'installation.json').read_text()) == receipt
    assert receipt['data_root'] == str(data) and receipt['soap'] == soap
    assert receipt['documentation'] == {'format': 'markdown', 'path': str(active / 'docs')}
    assert (active / 'docs/README.md').read_text() == '# Руководство\n'
    assert all(not (active / 'docs' / folder).exists() for folder in private)
    for book in ('planner', 'app'):
        assert (active / 'docs' / book / 'README.md').read_text() == '# ' + book + '\n'
    args = [c[0] for c in calls]
    assert not any('podman' in a or 'systemctl' in a or 'pytest' in a for a in args)
    assert not any('scripts/build_docs.py' in a or any('requirements-docs' in argument for argument in a) for a in args)
    assert any(a[1:] == ['scripts/app/build_image_web.py'] for a in args)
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
    assert any(a[1:] == ['scripts/planner/dependencies.py', 'soap-adapter-wheel'] for a in args)
    assert len(list((active / 'wheels').glob('asc_soap_adapter-*.whl'))) == 1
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


@pytest.mark.parametrize('failed_step', ['wheel', 'soap-adapter-wheel', 'scripts/app/check_runtime.py', 'soap', 'dpkg-query'])
def test_install_failure_does_not_activate_partial_environment(fake_build, failed_step):
    root, state, old, _, failure = fake_build
    failure.append(failed_step)
    with pytest.raises(RuntimeError, match='injected'):
        installer.install(state, root / 'data')
    assert (state / 'active').resolve() == old


def test_full_install_certifies_providers_before_replacing_legacy_release(fake_build, capsys):
    root, state, old, calls, _ = fake_build
    data = root / 'previous data'
    data.mkdir()
    (data / 'project').write_text('keep')
    (old / 'installation.json').write_text(json.dumps({'data_root': str(data)}))
    receipt = installer.install(state, None, science=True)
    active = (state / 'active').resolve()
    assert active != old and (data / 'project').read_text() == 'keep'
    assert json.loads((active / 'installation.json').read_text()) == receipt
    assert receipt['science'] and receipt['source_commit'] == 'a' * 40 and receipt['data_root'] == str(data)
    assert f'Активная ревизия APS {receipt["source_commit"]}' in capsys.readouterr().out
    assert receipt['soap_status']['active']['certified']
    args = [c[0] for c in calls]
    assert any('sync' in a and '--with-science' in a for a in args)
    assert any('ariadna-wheel' in a for a in args)
    assert any('install' in a and any(x.endswith('/asc_ariadna_runtime-fixture.whl') for x in a) for a in args)
    plugin = str(root / 'external/learning/decision_transformer')
    assert any('install' in a and plugin + '/requirements-extra.lock' in a for a in args)
    assert any('DecisionTransformerModel' in a[-1] and 'ariadna_data' in a[-1] for a in args)
    assert any('scripts/app/check_runtime.py' in a and 'a' * 40 in a for a in args)
    assert any('soap' in a and '--prepare-only' not in a and str(data) in a for a in args)


@pytest.mark.parametrize('bad_status', [None, {'state': 'AWAITING_INPUTS'}, {'state': 'READY', 'active': {'certified': False}}])
def test_full_install_keeps_active_and_projects_if_science_unavailable(fake_build, monkeypatch, bad_status):
    root, state, old, _, failures = fake_build
    data = root / 'old data'
    data.mkdir()
    saved = data / 'project'
    saved.write_text('keep')
    old_receipt = old / 'installation.json'
    old_receipt.write_text(json.dumps({'data_root': str(data)}))
    before = old_receipt.read_bytes()
    if bad_status is None:
        failures.append('ariadna-wheel')
    else:
        original = installer.command
        def unfinished(argv, **kwargs):
            return json.dumps(bad_status) if 'soap' in argv else original(argv, **kwargs)
        monkeypatch.setattr(installer, 'command', unfinished)
    with pytest.raises(RuntimeError, match='injected|SOAP'):
        installer.install(state, None, science=True)
    assert (state / 'active').resolve() == old
    assert old_receipt.read_bytes() == before and saved.read_text() == 'keep'


def test_finalize_uses_installed_environment_and_saved_data_without_reinstalling(fake_build, monkeypatch):
    root, state, _, calls, _ = fake_build
    data = root / 'persistent data'
    installer.install(state, data, science=False)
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
    installer.install(state, root / 'data', science=False)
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


def test_update_app_wheel_excludes_files_left_by_previous_setuptools_build(fake_build, monkeypatch):
    root, state, _, _, _ = fake_build
    checkout = Path(__file__).resolve().parents[3]
    app = root / 'src/app'
    package = app / 'backend'
    (package / 'web_assets').mkdir(parents=True)
    (package / '__init__.py').write_text('')
    (package / 'web_assets/index.html').write_text('current UI')
    obsolete = app / 'build/lib/aps_app'
    (obsolete / 'web_assets').mkdir(parents=True)
    (obsolete / 'removed.py').write_text('removed = True')
    (obsolete / 'web_assets/previous.js').write_text('previous UI')
    for path in ('src/app/pyproject.toml', 'src/app/setup.py', 'scripts/app/build_consumer.py', 'scripts/app/build_reference.py',
                 'scripts/checks/build.py', 'README.md', 'LICENSE', 'src/app/LICENSE', 'tutorials/README.md',
                 'external/learning/decision_transformer/aps_decision_transformer.py',
                 'external/learning/decision_transformer/pyproject.toml',
                 'external/learning/decision_transformer/requirements-extra.lock'):
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(checkout / path, root / path)

    original = installer.command
    def build_real_app(argv, **kwargs):
        if (app in argv and 'wheel' in argv) or 'scripts/app/build_consumer.py' in argv:
            subprocess.run([sys.executable, *map(str, argv[1:])], cwd=root,
                           env=dict(os.environ, PIP_NO_INDEX='1'), check=True)
            return
        return original(argv, **kwargs)

    monkeypatch.setattr(installer, 'command', build_real_app)
    installer.install(state, root / 'data', soap=False)
    wheel, = (state / 'active/wheels').glob('aps_app-*.whl')
    with zipfile.ZipFile(wheel) as archive:
        assert archive.read('aps_app/web_assets/index.html') == b'current UI'
        license_file, = (name for name in archive.namelist() if name.endswith('.dist-info/licenses/LICENSE'))
        assert archive.read(license_file) == (checkout / 'LICENSE').read_bytes()
        assert 'aps_app/removed.py' not in archive.namelist()
        assert 'aps_app/web_assets/previous.js' not in archive.namelist()


@pytest.mark.parametrize(('folder', 'wheel_prefix', 'obsolete'), [
    ('external/spacecraft/soap_adapter', 'asc_soap_adapter', 'soap_adapter/removed.py'),
    ('external/learning/decision_transformer', 'asc_aps_decision_transformer', 'removed.py'),
])
def test_update_provider_excludes_removed_module(fake_build, monkeypatch, folder, wheel_prefix, obsolete):
    root, state, _, _, _ = fake_build
    package = root / folder
    stale = package / 'build/lib' / obsolete
    stale.parent.mkdir(parents=True)
    stale.write_text('from_old_revision = True')
    target = root / 'installed-provider'
    if wheel_prefix == 'asc_soap_adapter':
        for name in ('scripts/planner/dependencies.py', 'pyproject.toml', 'external/dependency_manifests/sources.lock.json',
                     'external/dependency_manifests/requirements.lock', folder + '/src/soap_adapter/data/source.json'):
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(Path(__file__).resolve().parents[3] / name, root / name)
    original = installer.command

    def real_provider(argv, **kwargs):
        args = list(map(str, argv))
        if 'soap-adapter-wheel' in args and wheel_prefix == 'asc_soap_adapter':
            subprocess.run([sys.executable, *args[1:]], cwd=root, env=dict(os.environ, PIP_NO_INDEX='1'), check=True)
            return
        if ('pip' in args and ('install' in args or 'wheel' in args)
                and (Path(args[-1]).name == package.name or Path(args[-1]).name.startswith(wheel_prefix + '-'))):
            env = dict(os.environ, PIP_NO_INDEX='1', PIP_NO_DEPS='1', PIP_TARGET=str(target))
            subprocess.run([sys.executable, *args[1:]], cwd=root, env=env, check=True)
            return
        return original(argv, **kwargs)

    monkeypatch.setattr(installer, 'command', real_provider)
    installer.install(state, root / 'data', science=True)
    if folder.endswith('soap_adapter'):
        wheel, = (state / 'active/wheels').glob(wheel_prefix + '-*.whl')
        with zipfile.ZipFile(wheel) as archive:
            assert 'soap_adapter/__init__.py' in archive.namelist() and obsolete not in archive.namelist()
    else:
        assert (target / 'aps_decision_transformer.py').is_file()
        assert not (target / obsolete).exists()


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
    env = service.service_environment(tmp_path, '193.232.4.137', 'test-id', state=tmp_path)
    assert env['MISSION_PLANNER_ALLOWED_HOSTS'].split(',')[0] == '193.232.4.137'
    assert env['MISSION_PLANNER_AUTH_MODE'] == 'password'
    assert env['ALLOW_INSECURE_LAN'] == 'true' and env[service.MARKER] == 'test-id'
    assert 'MISSION_PLANNER_RESOURCE_CAPS' not in env
    assert env['MISSION_PLANNER_SOAP_ROOT'] == str(Path(service.__file__).resolve().parents[2] / 'external/spacecraft/soap_runtime')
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
        output = capsys.readouterr().out
        assert 'http://193.232.4.137:8080' in output
        assert 'publish-port.sh' not in output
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


@pytest.mark.parametrize('value', ['0', '65536', '-1', 'invalid'])
def test_invalid_port(value):
    with pytest.raises(service.argparse.ArgumentTypeError, match='2403_SERVICE_PORT_INVALID'):
        service.validate_port(value)


def test_scripts_parse_and_help_without_installing_or_starting():
    root = Path(__file__).resolve().parents[3]
    for filename in ('container-install.sh', 'container-start.sh'):
        subprocess.run(['bash', '-n', str(root / 'deploy' / filename)], check=True)
    result = subprocess.run(['bash', str(root / 'deploy/container-install.sh'), '--help'],
                            check=True, capture_output=True, text=True)
    assert '--without-soap' in result.stdout
    assert '--finalize-soap' in result.stdout
    assert '--with-science' in result.stdout


@pytest.mark.parametrize("folder", [None, "ide-docker", "ide-podman", "environment"])
def test_container_ide_uses_only_aps_session(tmp_path, monkeypatch, folder):
    monkeypatch.delenv("APS_WORKSPACE_GATEWAY_CONFIG", raising=False)
    monkeypatch.delenv("APS_SCRIPT_EXECUTOR", raising=False)
    if folder == "environment":
        monkeypatch.setenv("APS_WORKSPACE_GATEWAY_CONFIG", "/configured/gateway.json")
    elif folder:
        config = tmp_path / folder / "gateway.json"
        config.parent.mkdir()
        config.touch()
    env = service.service_environment(tmp_path, "127.0.0.1", "marker", state=tmp_path)
    assert "APS_WORKSPACE_GATEWAY_CONFIG" not in env
    assert env["APS_SCRIPT_EXECUTOR"] == "sandbox"


def test_engines_use_same_container_and_full_install(tmp_path):
    root = Path(__file__).resolve().parents[3]
    git = tmp_path / "git"
    git.write_text('#!/bin/bash\n[[ "$*" == *"bundle create - refs/heads/main" ]] && echo fixture\n')
    git.chmod(0o755)
    calls = []
    for engine in ("docker", "podman"):
        fake = tmp_path / engine
        fake.write_text('#!/bin/bash\necho "$*" >> "$TRACE"\nif [[ "$*" == *"exec -i"* ]]; then cat >/dev/null; fi\n')
        fake.chmod(0o755)
        trace = tmp_path / (engine + ".log")
        env = dict(os.environ, PATH=f"{tmp_path}:{os.environ['PATH']}", TRACE=str(trace))
        subprocess.run(["bash", root / "deploy/host/container.sh", engine, "create"], cwd=tmp_path, env=env, check=True)
        calls.append([s.removeprefix("--context default ") for s in trace.read_text().splitlines()])
    assert calls[0] == calls[1]
    create, = [s for s in calls[0] if s.startswith("run ")]
    assert "aps-install:/opt/aps" in create and "aps-data:/opt/aps/build/aps" in create
    assert "127.0.0.1:8080:8080" in create and "docker.io/library/ubuntu:24.04" in create
    assert calls[0][-1].endswith("bash deploy/container-install.sh")


def test_ppwms_default_prepares_verified_inputs_and_certifies_runtime(fake_build, monkeypatch):
    root, state, old, calls, _ = fake_build
    data = root / 'previous data'
    (old / 'installation.json').write_text(json.dumps({'data_root': str(data)}))
    monkeypatch.setenv('APS_CONTAINER_STATE', str(state))
    monkeypatch.delenv('APS_DATA_ROOT', raising=False)
    monkeypatch.setattr(sys, 'argv', ['container_install.py'])
    import fcntl
    lock = (state / 'service.lock')
    lock.touch()
    fstat = os.fstat
    monkeypatch.setattr(os, 'fstat', lambda fd: lock.stat() if fd == 9 else fstat(fd))
    monkeypatch.setattr(fcntl, 'flock', lambda *args: None)
    installer.main()
    receipt = json.loads((state / 'active/installation.json').read_text())
    assert receipt['science'] and receipt['soap_status']['active']['certified']
    args = [cmd for cmd, _ in calls]
    inputs = next(i for i, cmd in enumerate(args) if 'deploy/container/container_inputs.py' in cmd)
    assert args[inputs][1:] == ['-I', 'deploy/container/container_inputs.py', str(data)]
    assert next(i for i, cmd in enumerate(args) if 'ariadna-wheel' in cmd) < inputs
    assert inputs < next(i for i, cmd in enumerate(args) if 'soap' in cmd)
    training = str(root / 'external/dependency_manifests/requirements-training-cpu.lock')
    assert any('install' in cmd and training in cmd for cmd in args[:inputs])
    assert any('DecisionTransformerModel' in cmd[-1] and 'import torch' in cmd[-1] for cmd in args[:inputs])


def test_failed_science_inputs_leave_existing_install_and_database_intact(fake_build):
    root, state, old, _, failures = fake_build
    data = root / 'data'
    data.mkdir()
    database = data / 'saved-project'
    database.write_text('keep')
    failures.append('deploy/container/container_inputs.py')
    with pytest.raises(RuntimeError, match='injected'):
        installer.install(state, data, science=True)
    assert (state / 'active').resolve() == old
    assert database.read_text() == 'keep'


def test_model_input_sources_preserve_exact_bytes_and_reject_bad_downloads(tmp_path, monkeypatch):
    import io
    inputs = load('container_inputs')
    fixture = b'     2    0   -0.484165143790815e-03\n  2190 2190    0.000000000000000e+00'
    raw = b'header\ngfc     0    0    1.0d0\n' + b''.join(b'gfc' + line + b'\n' for line in fixture.splitlines())
    expected = {'sha256': hashlib.sha256(fixture).hexdigest(), 'size_bytes': len(fixture)}
    target = tmp_path / 'Files/EGM2008.dat'
    def gravity_download(data):
        def respond(url, **kwargs):
            assert url.endswith('/EGM2008.zip')
            content = io.BytesIO()
            with zipfile.ZipFile(content, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
                archive.writestr('EGM2008.gfc', data)
            content.seek(0)
            return content
        return respond

    monkeypatch.setattr(inputs, 'urlopen', gravity_download(raw))
    inputs.ensure(target, expected, tmp_path)
    assert target.read_bytes() == fixture
    monkeypatch.setattr(inputs, 'urlopen', lambda *a, **kw: pytest.fail('must use installed inputs'))
    inputs.ensure(target, expected, tmp_path)
    target.write_bytes(b'local custom data')
    with pytest.raises(RuntimeError, match='EGM2008.dat'):
        inputs.ensure(target, expected, tmp_path)
    assert target.read_bytes() == b'local custom data'
    target.unlink()
    monkeypatch.setattr(inputs, 'urlopen', gravity_download(raw.replace(b'2190', b'2191')))
    with pytest.raises(RuntimeError, match='EGM2008.dat'):
        inputs.ensure(target, expected, tmp_path)
    assert not list(target.parent.iterdir())
    (tmp_path / 'eop.txt').write_bytes(fixture)
    inputs.ensure(target.with_name('eop.txt'), expected, tmp_path)
    assert target.with_name('eop.txt').read_bytes() == fixture
    for name in ('de440.bsp', inputs.EPHEMERIS):
        def download(url, **kwargs):
            assert url.startswith('https://') and '.jpl.nasa.gov/' in url and url.endswith('/' + name)
            return io.BytesIO(fixture)
        monkeypatch.setattr(inputs, 'urlopen', download)
        inputs.ensure(target.with_name(name), expected, tmp_path)
        assert target.with_name(name).read_bytes() == fixture


def test_missing_model_input_reports_destination_and_keeps_old_files(tmp_path, monkeypatch):
    inputs = load('container_inputs')
    def offline(*args, **kwargs):
        raise TimeoutError('no network')
    monkeypatch.setattr(inputs, 'urlopen', offline)
    target = tmp_path / 'de440.bsp'
    with pytest.raises(RuntimeError, match=r'de440.bsp.*no network'):
        inputs.ensure(target, {'size_bytes': 3}, tmp_path)
    assert not list(tmp_path.iterdir())


def test_docker_and_podman_share_image_context():
    root = Path(__file__).resolve().parents[3]
    ignore = (root / '.dockerignore').read_text()
    assert {'.git', 'build', 'data', '**/node_modules'} <= set(ignore.splitlines())
    override = root / '.containerignore'
    assert not override.exists() or override.read_text() == ignore
    runtime = (root / 'Containerfile').read_text()
    science, connected = runtime.split("FROM app-runtime AS runtime")
    assert 'libseccomp2' in science
    assert 'APS_SCRIPT_EXECUTOR=sandbox' not in science
    assert 'APS_SCRIPT_EXECUTOR=sandbox' in connected
    assert 'code-server' not in runtime and 'AS workspace' not in runtime


def test_ppwms_verifies_each_snapshot_and_deduplicates_shared_inputs(tmp_path, monkeypatch):
    from aps_app.projects.inputs import examples
    from soap_adapter import payload
    from types import SimpleNamespace
    inputs = load('container_inputs')
    expected = {'size_bytes': 3, 'sha256': hashlib.sha256(b'abc').hexdigest()}
    seen = []
    calls = []

    def snapshot(key):
        seen.append(key)
        return key, {'files': {'ephemeris': expected}, 'id': key}, {}

    def files(data, entry):
        rows = [(data / 'table.cat', SimpleNamespace(to_dict=lambda: expected))]
        if entry['id'] == 'S09':
            rows.append((data / 'extra.cat', SimpleNamespace(to_dict=lambda: expected)))
        return rows

    monkeypatch.setattr(examples, 'load', snapshot)
    monkeypatch.setattr(examples, 'input_files', files)
    monkeypatch.setattr(payload, 'DEFAULT_INPUT_FILES', {})
    monkeypatch.setattr(inputs, 'ensure', lambda path, *_: calls.append(path.name))
    verify = inputs.verify
    def checking(path, ref):
        calls.append(path.name)
        verify(path, ref)

    monkeypatch.setattr(inputs, 'verify', checking)
    (tmp_path / 'table.cat').write_bytes(b'abc')
    with pytest.raises((RuntimeError, FileNotFoundError), match='extra.cat'):
        inputs.install_inputs(tmp_path)
    assert set(seen) == set(examples.EXAMPLES)
    assert calls == [inputs.EPHEMERIS, 'table.cat', 'extra.cat']
    (tmp_path / 'extra.cat').write_bytes(b'abc')
    calls.clear()
    inputs.install_inputs(tmp_path)
    assert calls == [inputs.EPHEMERIS, 'table.cat', 'extra.cat']
