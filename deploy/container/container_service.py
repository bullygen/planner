"""Web и две очереди внутри существующего контейнера, в переднем плане tmux.

Без Podman, systemd, SSH и фонового daemon. Завершение любой роли останавливает
остальные; сигналы относятся только к процессам этого запуска.
"""

import argparse
import fcntl
import ipaddress
import json
import os
from pathlib import Path
import runpy
import secrets
import signal
import stat
import socket
import subprocess
import sys
import time
import uuid
from urllib.request import Request

ROLES = ('web', 'worker', 'trainer')
MARKER = 'APS_CONTAINER_SERVICE_ID'


def validate_port(value):
    try:
        number = int(value)
    except ValueError:
        number = 0
    if not 1 <= number <= 65535:
        raise argparse.ArgumentTypeError('2403_SERVICE_PORT_INVALID: Порт должен быть в 1..65535')
    return number


def check_port(host, port):
    """Чужой listener не останавливается и не переиспользуется автоматически."""
    address = ipaddress.ip_address(host)
    with socket.socket(socket.AF_INET6 if address.version == 6 else socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            listener.bind((host, port))
        except OSError as error:
            raise RuntimeError(f'2402_SERVICE_BIND_FAILED: Не удалось открыть {host}:{port}: {error}. Выберите другой внутренний --port и соответствующий проброс контейнера.') from error


def bootstrap_password(state, *, mounted=Path('/run/secrets/bootstrap_admin_password')):
    """Use a site secret if provisioned. Never replace the first password on update."""
    if mounted.is_file():
        return mounted
    path = state / 'bootstrap_admin_password'
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise RuntimeError(f'2405_SERVICE_SECRET_PERMISSIONS: Нужен обычный файл владельца с правами 0600: {path}')
    else:
        with os.fdopen(fd, 'w') as stream:
            stream.write(secrets.token_urlsafe(24) + '\n')
    return path


def bootstrap_hint(secret, repository):
    if repository.name == 'repository' and secret == repository / 'build/container/bootstrap_admin_password':
        location = ('В защищённом контейнере PPWMS откройте «Файлы и результаты», '
                    'затем «Репозиторий». Путь к файлу первого входа admin '
                    'repository/build/container/bootstrap_admin_password.')
    else:
        location = f'Пароль для первого входа admin хранится в {secret}.'
    return location + ' При обновлении пароль в БД сохраняется.'


def service_environment(data_root, public_host, marker, *, state):
    """HTTP на явно запрошенном адресе; общие бюджеты видят текущую cgroup."""
    env = {key: value for key, value in os.environ.items()
           if key not in {'PYTHONPATH', 'PYTHONHOME', 'APS_WORKSPACE_GATEWAY_CONFIG',
                           'MISSION_PLANNER_RESOURCE_CAPS', 'MISSION_PLANNER_SOAP_ROOT'}}
    env.update(MISSION_PLANNER_DATA=str(data_root),
               MISSION_PLANNER_SOAP_ROOT=str(Path(__file__).resolve().parents[2] / 'external/spacecraft/soap_runtime'),
               MISSION_PLANNER_ALLOWED_HOSTS=','.join(dict.fromkeys([public_host, 'localhost', '127.0.0.1', '[::1]'])),
               ALLOW_INSECURE_LAN='true', MISSION_PLANNER_AUTH_MODE='password', PYTHONUNBUFFERED='1',
               MPLCONFIGDIR=str(data_root / 'system/matplotlib'))
    env['APS_SCRIPT_EXECUTOR'] = 'sandbox'
    env[MARKER] = marker
    for key in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
        env[key] = '1'
    return env


def role_commands(python, data_root, host, port):
    base = [str(python), '-I', '-m', 'aps_app.adapters.cli', '--data-root', str(data_root)]
    return {'web': [*base, 'serve', '--host', host, '--port', str(port), '--proxy-trusted-ips', ''],
            'worker': [*base, 'worker', '--kind', 'worker'],
            'trainer': [*base, 'worker', '--kind', 'trainer']}


def health(host, port, public_host):
    """Локальная проверка идентичности; не выдаётся за проверку host port mapping."""
    address = '127.0.0.1' if host == '0.0.0.0' else '::1' if host == '::' else host
    authority = f'[{address}]' if ':' in address else address
    request = Request(f'http://{authority}:{port}/health', headers={'Host': public_host})
    # Proxy переменные оператора не должны отправлять loopback health наружу.
    from urllib.request import ProxyHandler, build_opener
    with build_opener(ProxyHandler({})).open(request, timeout=1) as response:
        return response.status == 200 and json.load(response) == {'service': 'mission-planner', 'status': 'ok'}


def marked_processes(marker):
    """Включает native setsid после ухода parent; чужие процессы не выбираются."""
    import psutil
    result = []
    for process in psutil.process_iter():
        try:
            if process.pid != os.getpid() and process.environ().get(MARKER) == marker:
                result.append(process)
        except (psutil.NoSuchProcess, psutil.AccessDenied, ProcessLookupError):
            pass
    return result


def stop_roles(processes, marker, timeout):
    """Сначала worker получает TERM для pause/checkpoint, затем ограниченная уборка."""
    import psutil
    for process in processes.values():
        if process.poll() is None:
            try:
                process.terminate()
            except ProcessLookupError:
                pass
    deadline = time.monotonic() + timeout
    while any(process.poll() is None for process in processes.values()) and time.monotonic() < deadline:
        time.sleep(.1)
    # Worker обычно сам завершает дерево job. Уборка нужна также при падении роли.
    owned = marked_processes(marker)
    for process in owned:
        try:
            process.terminate()
        except psutil.NoSuchProcess:
            pass
    _, alive = psutil.wait_procs(owned, timeout=2)
    alive = set(alive) | set(marked_processes(marker))
    for process in alive:
        try:
            process.kill()
        except psutil.NoSuchProcess:
            pass
    psutil.wait_procs(list(alive), timeout=2)
    for process in processes.values():
        process.wait(timeout=5)


def supervise(commands, env, log_root, *, host, port, public_host, public_port,
              startup_timeout=60, shutdown_timeout=60):
    """Готовность означает живые три роли и HTTP health именно планировщика."""
    processes, streams = {}, []
    stopping = False

    def stop(_signal, _frame):
        nonlocal stopping
        stopping = True

    previous = {sig: signal.signal(sig, stop) for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)}
    log_root.mkdir(parents=True, exist_ok=True)
    try:
        for role in ROLES:
            if stopping:
                return
            stream = (log_root / (role + '.log')).open('ab')
            streams.append(stream)
            role_env = env.copy()
            if role != 'web':
                role_env.pop('APS_BOOTSTRAP_ADMIN_FILE', None)
            processes[role] = subprocess.Popen(commands[role], stdin=subprocess.DEVNULL, stdout=stream,
                                                stderr=stream, env=role_env, start_new_session=True)
        deadline, ready = time.monotonic() + startup_timeout, False
        while not stopping:
            for role, process in processes.items():
                if process.poll() is not None:
                    raise RuntimeError(f'2404_SERVICE_ROLE_EXITED: Роль {role} завершилась (exit={process.returncode}); журнал: {log_root / (role + ".log")}')
            if not ready:
                try:
                    ready = health(host, port, public_host)
                except (OSError, ValueError):
                    ready = False
                if ready:
                    print('Планировщик запущен в контейнере.\n'
                          f'Адрес при настроенном пробросе: http://{public_host}:{public_port}\n'
                          f'В контейнере: {host}:{port}. Журналы: {log_root}\n'
                          'Оставьте команду работать. Для остановки нажмите Ctrl+C.', flush=True)
                elif time.monotonic() >= deadline:
                    raise RuntimeError(f'2408_SERVICE_START_TIMEOUT: Web не прошёл health за {startup_timeout} s; журналы: {log_root}')
            time.sleep(.2)
    finally:
        try:
            stop_roles(processes, env[MARKER], shutdown_timeout)
        finally:
            for stream in streams:
                stream.close()
            for sig, handler in previous.items():
                signal.signal(sig, handler)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--state-root', type=Path, required=True)
    parser.add_argument('--host', default='0.0.0.0', type=lambda value: str(ipaddress.ip_address(value)))
    parser.add_argument('--port', type=validate_port, default=8080)
    parser.add_argument('--public-host', default='193.232.4.137', type=lambda value: str(ipaddress.ip_address(value)))
    parser.add_argument('--public-port', type=validate_port, default=8080)
    parser.add_argument('--shutdown-timeout', type=float, default=60.)
    args = parser.parse_args(argv)
    import math
    if not math.isfinite(args.shutdown_timeout) or args.shutdown_timeout <= 0:
        parser.error('2407_SERVICE_SHUTDOWN_TIMEOUT_INVALID: --shutdown-timeout должен быть положительным конечным числом секунд')
    state = args.state_root.resolve()
    with (state / 'service.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError('2300_CONTAINER_INSTALL_BUSY: Планировщик или установщик уже работают в этой папке') from None
        active = (state / 'active').resolve(strict=True)
        if Path(sys.prefix).resolve() != active / 'venv':
            raise RuntimeError('2313_CONTAINER_START_ENTRYPOINT: Запускайте bash deploy/container-start.sh из установленной среды')
        receipt = json.loads((active / 'installation.json').read_text())
        if receipt.get('schema') != 'aps-container-install-1.0' or receipt.get('runtime', {}).get('status') != 'passed':
            raise RuntimeError('2309_CONTAINER_RUNTIME_MISSING: Нет подтверждённой установки; повторите container-install.sh')
        data = Path(receipt['data_root'])
        check_port(args.host, args.port)
        public_host = f'[{args.public_host}]' if ':' in args.public_host else args.public_host
        environment = service_environment(data, public_host, uuid.uuid4().hex, state=state)
        secret = bootstrap_password(state)
        environment['APS_BOOTSTRAP_ADMIN_FILE'] = str(secret)
        print(bootstrap_hint(secret, Path(__file__).resolve().parents[2]), flush=True)
        commands = role_commands(sys.executable, data, args.host, args.port)
        # The isolated interpreter loads the deployment helper from this checkout.
        publisher = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'host/host-publish-port.py'))
        publisher['write_host_script'](state / 'publish-port.sh', bind=args.public_host,
                                       listen_port=args.public_port, host=args.host, target_port=args.port)
        supervise(commands, environment, state / 'logs', host=args.host, port=args.port,
                  public_host=public_host, public_port=args.public_port, shutdown_timeout=args.shutdown_timeout)


if __name__ == '__main__':
    try:
        main()
    except RuntimeError as error:
        raise SystemExit(str(error)) from None
    except (OSError, ValueError) as error:
        raise SystemExit(f'2660_DEPLOY_COMMAND_FAILED: Проверьте конфигурацию и журнал запуска. {error}') from None
