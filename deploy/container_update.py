"""Обновление существующей локальной установки. Вызывается docker-update.sh."""

import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import psutil


def stop_service(repo, state):
    """Остановить только supervisor этой установки и дождаться освобождения его блокировки."""
    with (state / 'service.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except BlockingIOError:
            pass
        prefix = ['-I', str(repo / 'deploy/container_service.py'), '--state-root']
        owners = []
        for process in psutil.process_iter(['cmdline']):
            args = process.info['cmdline'] or []
            if len(args) >= 5 and args[1:4] == prefix and Path(args[4]).resolve() == state:
                owners.append(process)
        if len(owners) != 1:
            raise RuntimeError('Установка занята другим процессом. Дождитесь его завершения.')
        owners[0].terminate()
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return
            except BlockingIOError:
                time.sleep(.2)
        raise RuntimeError('APS не успел завершить работу. Обновление отложено.')


def start_service(repo, state, public_port):
    logs = state / 'logs'
    logs.mkdir(exist_ok=True)
    path = logs / 'update-start.log'
    with path.open('w') as stream:
        service = subprocess.Popen(
            ['bash', 'deploy/container-start.sh', '--public-host', '127.0.0.1', '--public-port', str(public_port)],
            cwd=repo, stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT, start_new_session=True,
        )
    deadline = time.monotonic() + 75
    while service.poll() is None and time.monotonic() < deadline:
        if 'Планировщик запущен в контейнере.' in path.read_text():
            return
        time.sleep(.2)
    if service.poll() is None:
        service.terminate()
        service.wait(timeout=90)
    raise RuntimeError(f'Новая версия APS не запустилась. {path}:\n{path.read_text()}')


def update(repo, bundle, commit, public_port):
    def git(*args):
        return subprocess.check_output(['git', *args], cwd=repo, text=True).strip()

    state = Path(os.environ.get('APS_CONTAINER_STATE', repo / 'build/container')).resolve()
    with (state / 'docker-update.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if git('branch', '--show-current') != 'main' or git('status', '--porcelain', '--untracked-files=no'):
            raise RuntimeError('Для обновления требуется чистая ветка main в контейнере.')
        git('fetch', '--no-tags', str(bundle), 'refs/heads/main:refs/remotes/origin/main')
        if git('rev-parse', 'FETCH_HEAD') != commit:
            raise RuntimeError('Переданный Git-коммит не совпадает с опубликованной main.')
        git('merge-base', '--is-ancestor', 'HEAD', commit)
        git('read-tree', '--dry-run', '-u', '-m', 'HEAD', commit)

        stop_service(repo, state)
        git('merge', '--ff-only', '--no-overwrite-ignore', commit)
        subprocess.run(['bash', 'deploy/container-install.sh', '--with-science'], cwd=repo, check=True)
        receipt = json.loads((state / 'active/installation.json').read_text())
        if receipt.get('source_commit') != commit:
            raise RuntimeError('Активная установка не подтверждает опубликованный Git-коммит.')
        start_service(repo, state, public_port)


if __name__ == '__main__':
    try:
        update(Path.cwd(), Path(sys.argv[1]), sys.argv[2], int(sys.argv[3]))
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        sys.exit(f'Ошибка обновления APS: {error}')
