"""Остановить APS, обновить checkout из origin и запустить скрипт полученной ревизии."""

import fcntl
import json
import os
import re
from pathlib import Path
import subprocess
import sys
import time

import psutil


STARTUP_SECONDS = 75


def stop_service(repo, state):
    """Остановить только supervisor этой установки и дождаться освобождения его блокировки."""
    with (state / 'service.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return False
        except BlockingIOError:
            pass
        # Match the kernel's flock owner before inspecting its command line.
        info = os.fstat(lock.fileno())
        key = f'{os.major(info.st_dev):02x}:{os.minor(info.st_dev):02x}:{info.st_ino}'
        for line in Path('/proc/locks').read_text().splitlines():
            fields = line.split()
            if fields[1:4] != ['FLOCK', 'ADVISORY', 'WRITE'] or fields[5] != key or int(fields[4]) <= 0:
                continue
            try:
                process = psutil.Process(int(fields[4]))
                args = process.cmdline()
                # The previous supervisor may still run when a checkout has already moved.
                supervisors = {str(repo / path) for path in ('deploy/container_service.py', 'deploy/container/container_service.py')}
                if (len(args) < 5 or args[1] != '-I' or args[2] not in supervisors or args[3] != '--state-root'
                        or Path(args[4]).resolve() != state):
                    raise RuntimeError('2300_CONTAINER_INSTALL_BUSY: Установка занята другим процессом. Дождитесь его завершения.')
                process.terminate()
            except psutil.NoSuchProcess:
                pass
            break
        else:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return False
            except BlockingIOError:
                raise RuntimeError('2300_CONTAINER_INSTALL_BUSY: Установка занята другим процессом. Дождитесь его завершения.') from None
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return True
            except BlockingIOError:
                time.sleep(.2)
        raise RuntimeError('2406_SERVICE_SHUTDOWN_TIMEOUT: APS не успел завершить работу за 90 с.')


def start_service(repo, state, public_port, commit):
    logs = state / 'logs'
    logs.mkdir(exist_ok=True)
    path = logs / 'update-start.log'
    print(f'Подготовка и запуск APS {commit}. Журнал в контейнере: {path}', flush=True)
    with path.open('w') as stream:
        service = subprocess.Popen(
            ['bash', 'deploy/container-start.sh', '--update', '--public-host', '127.0.0.1',
             '--public-port', str(public_port)],
            cwd=repo, stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT, start_new_session=True,
        )
    # A full build may take much longer than service startup. Start timing only
    # once its verified release is active or the child has exec'd the supervisor.
    deadline = None
    expected = str(repo / 'deploy/container/container_service.py')
    marker = 'Планировщик запущен в контейнере.'.encode()
    problem = None
    with path.open('rb') as log:
        while service.poll() is None:
            log.seek(max(0, os.fstat(log.fileno()).st_size - 4000))
            tail = log.read()
            try:
                receipt = json.loads((state / 'active/installation.json').read_text())
                active = receipt.get('science') and receipt.get('source_commit') == commit
            except (FileNotFoundError, ValueError):
                active = False
            if marker in tail.splitlines():
                if active:
                    return
                problem = '2307_CONTAINER_RELEASE_MISMATCH: Активная установка не подтверждает опубликованный Git-коммит.'
                break
            if deadline is None:
                try:
                    in_supervisor = expected in psutil.Process(service.pid).cmdline()[1:3]
                except psutil.NoSuchProcess:
                    break
                if active or in_supervisor:
                    deadline = time.monotonic() + STARTUP_SECONDS
            elif time.monotonic() >= deadline:
                problem = f'2408_SERVICE_START_TIMEOUT: Сервис не подтвердил готовность за {STARTUP_SECONDS:g} с.'
                break
            time.sleep(.2)
        if service.poll() is None:
            service.terminate()
            service.wait(timeout=90)
        log.seek(max(0, os.fstat(log.fileno()).st_size - 4000))
        tail = log.read().decode(errors='replace')
    reason = problem or f'2314_CONTAINER_START_FAILED: Команда запуска завершилась (код {service.returncode}).'
    raise RuntimeError(f'{reason} Журнал {path}:\n{tail}')


def update(repo, public_port):
    def git(*args):
        return subprocess.check_output(['git', *args], cwd=repo, text=True).strip()

    if not 1 <= public_port <= 65535:
        raise ValueError('2403_SERVICE_PORT_INVALID: Порт должен быть в диапазоне от 1 до 65535.')
    state = Path(os.environ.get('APS_CONTAINER_STATE', repo / 'build/container')).resolve()
    with (state / 'docker-update.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if git('branch', '--show-current') != 'main' or git('status', '--porcelain', '--untracked-files=no'):
            raise RuntimeError('2294_CONTAINER_CHECKOUT_DIRTY: Для обновления требуется чистая ветка main в контейнере.')
        # Legacy deployments may already have a private Git remote configured.
        origin = git('remote', 'get-url', 'origin')
        bundle = repo / '.git/aps-source.bundle'
        if origin == str(bundle):
            if not bundle.is_file() or bundle.is_symlink():
                raise RuntimeError('2312_CONTAINER_SOURCE_BUNDLE_MISSING: Запустите обновление на хосте через deploy/host/container.sh.')
        elif not (origin.startswith(('https://', 'ssh://')) or re.match(r'^[^/:\s]+:(?![:/]).+', origin)):
            raise RuntimeError('2305_CONTAINER_ORIGIN_INVALID: Проверьте адрес origin в checkout контейнера перед обновлением.')
        stop_service(repo, state)
        try:
            # Git merge normally overwrites ignored paths when new tracked files
            # have the same names. Keep those local files, including project data.
            git('-c', 'branch.main.mergeOptions=--no-overwrite-ignore', 'pull', '--ff-only', 'origin', 'main')
            commit = git('rev-parse', 'FETCH_HEAD')
            if git('rev-parse', 'HEAD') != commit:
                raise RuntimeError('2297_CONTAINER_HEAD_DIVERGED: HEAD не совпадает с опубликованной main. Сохранены локальные коммиты.')
            start_service(repo, state, public_port, commit)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
            raise RuntimeError(f'2318_CONTAINER_UPDATE_INTERRUPTED: APS остановлен. {error}') from error
    print(f'Запущена ревизия APS {commit}. http://127.0.0.1:{public_port}/workbench/', flush=True)


if __name__ == '__main__':
    stop_requested = sys.argv[1:] == ['--stop']
    try:
        if stop_requested:
            repo = Path.cwd()
            state = Path(os.environ.get('APS_CONTAINER_STATE', repo / 'build/container')).resolve()
            stopped = stop_service(repo, state)
            print('Служба APS остановлена.' if stopped else 'Служба APS уже остановлена.')
        elif len(sys.argv) > 2:
            raise ValueError('2316_CONTAINER_UPDATE_ARGUMENTS: Укажите один публичный порт или используйте 8080 по умолчанию.')
        else:
            try:
                port = int(sys.argv[1]) if len(sys.argv) == 2 else 8080
            except ValueError:
                raise ValueError('2403_SERVICE_PORT_INVALID: Укажите целый номер порта от 1 до 65535.') from None
            update(Path.cwd(), port)
    except (ValueError, RuntimeError) as error:
        sys.exit(str(error))
    except (OSError, subprocess.SubprocessError) as error:
        action = 'остановки' if stop_requested else 'обновления'
        sys.exit(f'2660_DEPLOY_COMMAND_FAILED: Ошибка {action} APS: {error}')
