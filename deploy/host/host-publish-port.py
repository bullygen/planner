"""Однократная публикация порта существующего Podman-контейнера.

systemd принимает TCP; podman exec передаёт байты в loopback контейнера.
Контейнер не пересоздаётся, его адрес и сетевой режим не используются.
При старте APS готовит автономный sh для хоста. Здесь также доступен Python CLI
для установки тех же unit-файлов непосредственно на хосте.
"""

import argparse
import ipaddress
import json
import os
import pwd
import re
import shutil
import socket
import subprocess
import tempfile
from pathlib import Path

# Этот небольшой соединитель исполняется Python из ОС контейнера. Ни пакеты
# приложения, ни изменяемые пути checkout/venv для проброса не требуются.
RELAY_TEMPLATE = '''import os
import socket
import sys
import threading

def forward():
    with socket.create_connection((%r, int(sys.argv[1])), timeout=5) as backend:
        backend.settimeout(None)
        def upload():
            try:
                while True:
                    chunk = os.read(0, 65536)
                    if not chunk:
                        backend.shutdown(socket.SHUT_WR)
                        return
                    backend.sendall(chunk)
            except OSError:
                try:
                    backend.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
        threading.Thread(target=upload, daemon=True).start()
        while True:
            chunk = backend.recv(65536)
            if not chunk:
                return
            sys.stdout.buffer.write(chunk)
            sys.stdout.buffer.flush()

try:
    forward()
except OSError as error:
    print('2662_HOST_RELAY_IO: APS port: ' + str(error), file=sys.stderr)
    sys.exit(1)
'''
RELAY = RELAY_TEMPLATE % '127.0.0.1'


def run(*args, check=True):
    return subprocess.run(list(map(str, args)), check=check, text=True, capture_output=True)


def port(value):
    try:
        number = int(value)
    except ValueError:
        number = 0
    if not 1024 <= number <= 65535:
        raise argparse.ArgumentTypeError('2349_HOST_PORT_INVALID: Порт должен быть в диапазоне 1024..65535')
    return number


def quote_unit(argument):
    """Один аргумент ExecStart; это синтаксис systemd, не shell."""
    return json.dumps(str(argument), ensure_ascii=False).replace('%', '%%').replace('$', '$$')


def unit_files(podman, container_id, bind, listen_port, target_port, *, system, target_host='127.0.0.1'):
    name = f'aps-port-{listen_port}'
    endpoint = f'[{bind}]:{listen_port}' if ':' in bind else f'{bind}:{listen_port}'
    command = [podman, 'exec', '--interactive', '--detach-keys=', '--user', '0',
               container_id, '/usr/bin/python3', '-I', '-c', RELAY_TEMPLATE % target_host, str(target_port)]
    marker = '# Managed by APS host-publish-port.py\n'
    # ID сохраняет привязку к тому же контейнеру после restart. Если контейнер
    # удалён, одинаковое имя у другого контейнера не перенаправляет ему трафик.
    identity = f'# Container ID: {container_id}\n# Target port: {target_port}\n'
    return {
        f'{name}.socket': marker + identity + f'''[Unit]
Description=APS TCP port {listen_port}

[Socket]
ListenStream={endpoint.replace('%', '%%')}
Accept=yes
FreeBind=yes
MaxConnections=128

[Install]
WantedBy={'sockets.target' if system else 'default.target'}
''',
        f'{name}@.service': marker + identity + f'''[Unit]
Description=APS TCP connection to container
CollectMode=inactive-or-failed

[Service]
ExecStart={' '.join(map(quote_unit, command))}
StandardInput=socket
StandardOutput=socket
StandardError=journal
''',
    }


def write_host_script(destination, *, bind, listen_port, host, target_port):
    """Prepare a stand-alone POSIX shell installer inside the container."""
    public = ipaddress.ip_address(bind)
    if getattr(public, 'scope_id', None) and not re.fullmatch(r'[A-Za-z0-9_.+-]+', public.scope_id):
        raise ValueError('2347_HOST_IPV6_INTERFACE_INVALID: Некорректное имя сетевого интерфейса в публичном IPv6-адресе.')
    address = ipaddress.ip_address(host)
    if address.is_unspecified:
        address = ipaddress.ip_address('127.0.0.1' if address.version == 4 else '::1')
    units = unit_files('@PODMAN_PATH@', '@CONTAINER_ID@', bind, listen_port, target_port,
                       system=False, target_host=str(address))
    name = f'aps-port-{listen_port}'
    script = Path(__file__).with_name('publish-port.sh.in').read_text()
    endpoint = f'[{bind}]:{listen_port}' if ':' in bind else f'{bind}:{listen_port}'
    socket_unit = units[name + '.socket'].replace('WantedBy=default.target', 'WantedBy=@WANTED_BY@')
    for token, value in (('@LISTEN_PORT@', str(listen_port)), ('@TARGET_PORT@', str(target_port)),
                         ('@ENDPOINT@', endpoint), ('@SOCKET_UNIT@', socket_unit.rstrip()),
                         ('@SERVICE_UNIT@', units[name + '@.service'].rstrip())):
        script = script.replace(token, value)
    fd, filename = tempfile.mkstemp(dir=destination.parent)
    temporary = Path(filename)
    try:
        with os.fdopen(fd, 'w') as output:
            output.write(script)
            os.fchmod(fd, 0o755)
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)


def install(container, bind, listen_port, target_port):
    if Path('/run/.containerenv').exists() or Path('/.dockerenv').exists():
        raise RuntimeError('2353_HOST_RELAY_CONTEXT: Эту команду выполняют на хосте, где запущен Podman, вне контейнера.')
    for program in ('podman', 'systemctl'):
        if not shutil.which(program):
            raise RuntimeError(f'2350_HOST_PROGRAM_MISSING: На хосте не найден {program}.')
    podman = shutil.which('podman')
    info = json.loads(run(podman, 'inspect', '--type', 'container', '--', container).stdout)[0]
    container_id = info['Id']
    if not re.fullmatch(r'[0-9a-f]{64}', container_id):
        raise RuntimeError('2345_HOST_CONTAINER_ID_INVALID: Podman вернул некорректный ID контейнера.')
    if not info['State']['Running']:
        raise RuntimeError('2346_HOST_CONTAINER_STOPPED: Сначала запустите сам контейнер в PPWMS; планировщик можно оставить выключенным.')
    run(podman, 'exec', '--user', '0', container_id, '/usr/bin/python3', '-I', '-c',
        'import socket, threading; print("ok")')
    system = os.geteuid() == 0
    control = ['systemctl'] + ([] if system else ['--user'])
    # Проверяем доступ к systemd до записи файлов. Запуск из host SSH-сессии
    # должен выполняться владельцем контейнера, а не случайным sudo-пользователем.
    run(*control, 'show-environment')
    if not system:
        user = pwd.getpwuid(os.getuid()).pw_name
        linger = run('loginctl', 'show-user', user, '--property=Linger', '--value').stdout.strip()
        if linger != 'yes':
            raise RuntimeError('2348_HOST_LINGER_DISABLED: Для работы после выхода и перезагрузки один раз выполните на хосте '
                               'sudo loginctl enable-linger "$(id -un)", затем повторите команду.')
    directory = (Path('/etc/systemd/system') if system else
                 Path(os.environ.get('XDG_CONFIG_HOME', Path.home() / '.config')) / 'systemd/user')
    units = unit_files(podman, container_id, bind, listen_port, target_port, system=system)
    # Повтор того же вызова допустим; чужие unit-файлы и другую привязку не меняем.
    for filename, content in units.items():
        path = directory / filename
        if path.exists() and path.read_text() != content:
            raise RuntimeError(f'2352_HOST_RELAY_CONFIG_CONFLICT: {path} уже содержит другую настройку. Выберите другой --port '
                               'или сначала удалите прежний проброс по инструкции.')
        # show читает свойства экземпляра, а голый шаблон @.service отклоняет.
        # Проверочный экземпляр не запускается; FragmentPath указывает на шаблон
        # (либо на конфликтующий файл конкретного экземпляра).
        lookup = filename.replace('@.service', '@aps-port-check.service')
        loaded = run(*control, 'show', lookup, '--property=FragmentPath', '--value').stdout.strip()
        if loaded and Path(loaded) != path:
            raise RuntimeError(f'2354_HOST_UNIT_CONFLICT: Имя {filename} уже используется: {loaded}')
    name = f'aps-port-{listen_port}.socket'
    active = run(*control, 'is-active', '--quiet', name, check=False).returncode == 0
    if not active:
        family = socket.AF_INET6 if ':' in bind else socket.AF_INET
        with socket.socket(family) as probe:
            probe.bind((bind, listen_port))
    directory.mkdir(parents=True, exist_ok=True)
    for filename, content in units.items():
        path = directory / filename
        if not path.exists():
            path.write_text(content)
    run(*control, 'daemon-reload')
    run(*control, 'enable', '--now', name)
    run(*control, 'is-active', '--quiet', name)
    print(f'Постоянный TCP-проброс включён: {bind}:{listen_port} в контейнер {container_id[:12]}:{target_port}')
    print('Теперь запускайте/останавливайте планировщик из веб-терминала обычными командами.')
    print('Проброс переживает остановку планировщика, restart того же контейнера и перезагрузку хоста.')
    print('Проверка планировщика из браузера выполняется отдельно после его запуска.')
    print('Статус: ' + ' '.join([*control, 'status', name]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--container', required=True, help='Имя или ID уже установленного контейнера')
    parser.add_argument('--bind', default='193.232.4.137', type=ipaddress.ip_address)
    parser.add_argument('--port', type=port, default=8080)
    parser.add_argument('--target-port', type=port, default=8080)
    args = parser.parse_args()
    try:
        install(args.container, str(args.bind), args.port, args.target_port)
    except subprocess.CalledProcessError as error:
        raise SystemExit('2351_HOST_RELAY_COMMAND_FAILED: ' + ((error.stderr or error.stdout).strip() or str(error))) from None
    except OSError as error:
        raise SystemExit(f'2662_HOST_RELAY_IO: Проверьте адрес и порт службы. {error}') from None
    except (RuntimeError, ValueError) as error:
        raise SystemExit(str(error)) from None


if __name__ == '__main__':
    main()
