"""TCP через stdin/stdout: бинарные данные, half-close и перезапуск backend."""

import importlib.util
import io
import socket
import subprocess
import sys
import threading
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location('host_port',
    Path(__file__).resolve().parents[3] / 'deploy/host/host-publish-port.py')
host_port = importlib.util.module_from_spec(spec)
spec.loader.exec_module(host_port)


def relay(port):
    return subprocess.Popen([sys.executable, '-I', '-c', host_port.RELAY, str(port)],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def listen(port=0):
    server = socket.socket()
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(('127.0.0.1', port))
    server.listen()
    server.settimeout(5)
    return server


def test_binary_upload_half_close_and_large_response():
    # Все байты, включая последовательность detach Ctrl+P Ctrl+Q, должны пройти
    # без TTY-преобразований. Ответ приходит лишь после EOF в направлении upload.
    body = bytes(range(256)) * 8192
    response = body[::-1] * 2
    received = io.BytesIO()
    with listen() as server:
        def backend():
            with server.accept()[0] as connection:
                connection.settimeout(5)
                while chunk := connection.recv(65536):
                    received.write(chunk)
                connection.sendall(response)
        thread = threading.Thread(target=backend)
        thread.start()
        with relay(server.getsockname()[1]) as process:
            output, error = process.communicate(body, timeout=10)
        thread.join(timeout=5)
    assert not thread.is_alive()
    assert process.returncode == 0 and error == b''
    assert received.getvalue() == body
    assert output == response


def test_keepalive_stream_and_backend_restart():
    with listen() as initial:
        port = initial.getsockname()[1]
    # Тот же опубликованный адрес должен обслуживать следующие подключения
    # после остановки/старта приложения, без повторной установки проброса.
    for iteration in range(2):
        with listen(port) as server:
            def backend():
                with server.accept()[0] as connection:
                    connection.settimeout(5)
                    for _ in range(2):
                        assert connection.recv(4) == b'ping'
                        connection.sendall(b'pong')
            thread = threading.Thread(target=backend)
            thread.start()
            with relay(port) as process:
                try:
                    for _ in range(2):
                        process.stdin.write(b'ping')
                        process.stdin.flush()
                        # Ответ до EOF stdin: read-all здесь привёл бы к зависанию.
                        import select
                        assert select.select([process.stdout], [], [], 5)[0]
                        assert process.stdout.read(4) == b'pong'
                    process.wait(timeout=5)
                finally:
                    if process.poll() is None:
                        process.kill()
            thread.join(timeout=5)
            assert not thread.is_alive() and process.returncode == 0
        with relay(port) as offline:
            output, error = offline.communicate(b'GET / HTTP/1.0\r\n\r\n', timeout=5)
        assert offline.returncode != 0 and output == b''
        assert b'APS port:' in error


@pytest.fixture
def host(tmp_path, monkeypatch):
    calls = []
    container_id = 'a' * 64
    original_exists = Path.exists
    monkeypatch.setattr(Path, 'exists', lambda p: False if str(p) in
                        ('/run/.containerenv', '/.dockerenv') else original_exists(p))
    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path))
    monkeypatch.setattr(host_port.os, 'geteuid', lambda: 1000)
    monkeypatch.setattr(host_port.shutil, 'which', lambda program: '/usr/bin/' + program)
    def run(*args, check=True):
        calls.append(args)
        output = ''
        code = 0
        if 'inspect' in args:
            output = '{"Id": "' + container_id + '", "State": {"Running": true}}'
            output = '[' + output + ']'
        elif 'show-user' in args:
            output = 'yes'
        elif 'show' in args and any(arg.endswith('@.service') for arg in args):
            # systemctl show принимает экземпляр, но не голое имя шаблона.
            raise subprocess.CalledProcessError(1, args, stderr=
                'Failed to get properties: Unit name is neither a valid invocation ID nor unit name.')
        elif 'is-active' in args:
            code = 1 if check is False else 0
        return subprocess.CompletedProcess(args, code, output, '')
    monkeypatch.setattr(host_port, 'run', run)
    return tmp_path, calls, container_id


def test_occupied_host_port_keeps_existing_listener_and_units_untouched(host):
    root, calls, _ = host
    with listen() as existing:
        port = existing.getsockname()[1]
        with pytest.raises(OSError):
            host_port.install('planner', '127.0.0.1', port, 8080)
        with socket.create_connection(existing.getsockname(), timeout=1):
            existing.accept()[0].close()
    assert not (root / 'systemd').exists()
    assert not any('enable' in call or 'daemon-reload' in call for call in calls)


def test_install_pins_identity_and_does_not_mutate_container(host):
    root, calls, container_id = host
    with listen() as probe:
        port = probe.getsockname()[1]
    host_port.install('planner', '127.0.0.1', port, 8080)
    unit = (root / f'systemd/user/aps-port-{port}@.service').read_text()
    assert container_id in unit and '--detach-keys=' in unit
    assert 'StandardInput=socket' in unit and 'StandardError=journal' in unit
    operations = [call[1] for call in calls if call[0] == '/usr/bin/podman']
    assert operations == ['inspect', 'exec']
    assert any(call[:3] == ('systemctl', '--user', 'enable') for call in calls)
    # Чужое содержимое не перезаписывается даже при повторной установке.
    socket_path = root / f'systemd/user/aps-port-{port}.socket'
    socket_path.write_text('another service\n')
    with pytest.raises(RuntimeError, match='другую настройку'):
        host_port.install('planner', '127.0.0.1', port, 8080)
    assert socket_path.read_text() == 'another service\n'


def test_foreign_template_is_rejected_before_writing_units(host, monkeypatch):
    root, calls, _ = host
    original = host_port.run
    def foreign_template(*args, **kwargs):
        result = original(*args, **kwargs)
        if 'show' in args and any('@' in arg and arg.endswith('.service') for arg in args):
            result.stdout = '/usr/lib/systemd/user/aps-port-8080@.service\n'
        return result
    monkeypatch.setattr(host_port, 'run', foreign_template)
    with pytest.raises(RuntimeError, match='уже используется'):
        host_port.install('planner', '127.0.0.1', 8080, 8080)
    assert not (root / 'systemd').exists()
    assert not any('enable' in call for call in calls)


def test_install_again_keeps_same_units(host):
    root, calls, _ = host
    with listen() as probe:
        port = probe.getsockname()[1]
    host_port.install('planner', '127.0.0.1', port, 8080)
    units = {path: path.read_bytes() for path in (root / 'systemd/user').iterdir()}
    host_port.install('planner', '127.0.0.1', port, 8080)
    assert all(path.read_bytes() == content for path, content in units.items())
    assert len([call for call in calls if 'enable' in call]) == 2


def test_linger_required_before_installing_anything(host, monkeypatch):
    root, calls, _ = host
    original = host_port.run
    def no_linger(*args, **kwargs):
        result = original(*args, **kwargs)
        if 'show-user' in args:
            result.stdout = 'no'
        return result
    monkeypatch.setattr(host_port, 'run', no_linger)
    with pytest.raises(RuntimeError, match='enable-linger'):
        host_port.install('planner', '127.0.0.1', 8080, 8080)
    assert not (root / 'systemd').exists()
    assert not any('enable' in call for call in calls)


@pytest.mark.skipif(any(Path(p).exists() for p in ('/run/.containerenv', '/.dockerenv')),
                    reason='The host activation script runs outside containers')
def test_copied_host_script_needs_no_host_python_or_checkout(tmp_path):
    import os
    import shutil

    script = tmp_path / 'copied.sh'
    host_port.write_host_script(script, bind='127.0.0.1', listen_port=18088, host='0.0.0.0', target_port=8080)
    tools = tmp_path / 'host tools $5 & 10%'
    tools.mkdir()
    for name in ('sed', 'flock', 'ln', 'rm', 'cmp', 'mktemp', 'mkdir'):
        (tools / name).symlink_to(shutil.which(name))
    container_id = 'e' * 64
    mocks = {
        'podman': 'case "$1" in inspect) echo "' + container_id + ' true" ;; exec) exit 0 ;; *) exit 2 ;; esac',
        'id': 'case "$1" in -u) echo 1000 ;; -un) echo aps ;; esac',
        'loginctl': 'echo yes',
        'systemctl': '''[ "$1" = --user ] || exit 2
shift
echo "$*" >> "$CALLS"
case "$1" in
    is-active) [ -e "$ACTIVE" ] ;;
    start) [ -z "${BUSY:-}" ] && : > "$ACTIVE" ;;
    *) exit 0 ;;
esac''',
    }
    for name, body in mocks.items():
        program = tools / name
        program.write_text('#!/bin/sh\n' + body + '\n')
        program.chmod(0o755)
    calls = tmp_path / 'systemctl.log'
    active = tmp_path / 'active'
    env = dict(os.environ, PATH=str(tools), XDG_CONFIG_HOME=str(tmp_path / 'config'),
               ACTIVE=str(active), CALLS=str(calls))
    command = ['/bin/sh', str(script), 'experiment']
    directory = tmp_path / 'config/systemd/user'
    busy = subprocess.run(command, cwd=tmp_path, env=dict(env, BUSY='1'), capture_output=True)
    assert busy.returncode == 1 and b'2351_HOST_RELAY_COMMAND_FAILED' in busy.stderr
    assert not list(directory.glob('aps-port-*'))
    subprocess.run(command, cwd=tmp_path, env=env, check=True)
    expected = host_port.unit_files(str(tools / 'podman'), container_id, '127.0.0.1', 18088, 8080, system=False)
    assert {f.name: f.read_text() for f in directory.iterdir()} == expected
    subprocess.run(command, cwd=tmp_path, env=env, check=True)
    assert calls.read_text().splitlines().count('start aps-port-18088.socket') == 2  # one busy, one successful
    unit = directory / 'aps-port-18088.socket'
    unit.write_text('Foreign socket\n')
    conflict = subprocess.run(command, cwd=tmp_path, env=env, capture_output=True)
    assert conflict.returncode == 1 and b'2352_HOST_RELAY_CONFIG_CONFLICT' in conflict.stderr
    assert unit.read_text() == 'Foreign socket\n'


def test_start_prepares_ipv6_endpoint_and_relay_in_copied_script(tmp_path):
    script = tmp_path / 'publish-port.sh'
    host_port.write_host_script(script, bind='::1', listen_port=18088, host='::', target_port=8080)
    subprocess.run(['/bin/sh', '-n', str(script)], check=True)
    rendered = script.read_text()
    assert 'ListenStream=[::1]:18088' in rendered
    assert "socket.create_connection(('::1', int(sys.argv[1]))" in rendered
    with pytest.raises(ValueError, match='2347_HOST_IPV6_INTERFACE_INVALID'):
        host_port.write_host_script(script, bind='fe80::1%$(id)', listen_port=18088, host='::', target_port=8080)
    assert script.read_text() == rendered
