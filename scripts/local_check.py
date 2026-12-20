"""Локальная проверка в cgroup: 1 GiB RAM, без swap, один CPU.

Обычный предел времени — 60 s; явно разрешённый владельцем --tutorial
даёт туториалу до 600 s с прежними ограничениями памяти, CPU и числа задач.

Не запускает реальные сценарии и не делает тест обязательным. Команду выбирает
разработчик. Если ядро не подтвердило пределы, команда вообще не запускается.
Для серверных расчётов используются отдельные Podman/Quadlet limits.
"""

import fcntl
import os
from pathlib import Path
import shutil
import subprocess
import sys
import uuid

MAX_BYTES = 1024**3
CHECK_SECONDS = 60
TUTORIAL_SECONDS = 600


def check_cgroup():
    """Проверить фактические kernel limits до импорта научных библиотек."""
    line = next((line for line in Path('/proc/self/cgroup').read_text().splitlines() if line.startswith('0::')), None)
    if line is None:
        raise RuntimeError('2474_CHECK_CGROUP_REQUIRED: Для локальной проверки требуется cgroup v2')
    root = Path('/sys/fs/cgroup') / line[3:].lstrip('/')
    memory = (root / 'memory.max').read_text().strip()
    swap = (root / 'memory.swap.max').read_text().strip()
    if memory == 'max' or int(memory) > MAX_BYTES or swap != '0':
        raise RuntimeError('2473_CHECK_CGROUP_LIMITS: Ядро не подтвердило RAM/swap limits; команда не запущена')
    return root


def main():
    """Без неограниченного fallback, без shell и без параллельных local checks."""
    arguments = sys.argv[1:]
    tutorial = arguments[:1] == ['--tutorial']
    if tutorial:
        arguments = arguments[1:]
    runtime_seconds = TUTORIAL_SECONDS if tutorial else CHECK_SECONDS
    if arguments[:1] == ['--inside-unit']:
        root = check_cgroup()
        print(f'Локальный предел: RAM={MAX_BYTES}, swap=0, time={runtime_seconds} s, cgroup={root.name}', flush=True)
        # Считываем peak до удаления transient cgroup. Сводка systemd может
        # не обновить пик после последнего события и не заменяет этот счётчик.
        result = subprocess.run(arguments[1:], check=False)
        peak = int((root / 'memory.peak').read_text().strip())
        events = dict(line.split() for line in (root / 'memory.events').read_text().splitlines())
        tasks = dict(line.split() for line in (root / 'pids.events').read_text().splitlines())
        print(f'Память cgroup по ядру: peak={peak / 1024**2:.2f} MiB; '
              f'limit={MAX_BYTES / 1024**2:.0f} MiB; '
              f'max_events={events.get("max", "?")}; oom_kill={events.get("oom_kill", "?")}; '
              f'tasks_max_events={tasks.get("max", "?")}',
              file=sys.stderr, flush=True)
        return result.returncode if result.returncode >= 0 else 128 - result.returncode
    if arguments[:1] == ['--']:
        arguments = arguments[1:]
    if not arguments:
        print('2475_CHECK_COMMAND_REQUIRED: Пример: python3 scripts/local_check.py -- .venv/bin/python -m pytest -q tests/planner/runtime/test_memory_limits.py')
        return 2
    if shutil.which('systemd-run') is None:
        raise RuntimeError('2514_CHECK_SYSTEMD_REQUIRED: Нет systemd-run; локальная команда не запускается без cgroup')
    available = next(int(line.split()[1]) * 1024 for line in Path('/proc/meminfo').read_text().splitlines()
                     if line.startswith('MemAvailable:'))
    if available < 4 * MAX_BYTES:
        raise RuntimeError('2486_CHECK_MEMORY_AVAILABLE: Доступно менее 4 GiB RAM; локальная проверка отложена')
    with open(f'/tmp/aps-local-check-{os.getuid()}.lock', 'w') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise RuntimeError('2471_CHECK_BUSY: Другая локальная проверка уже выполняется') from error
        unit = 'aps-local-check-' + uuid.uuid4().hex
        command = ['systemd-run', '--user', '--wait', '--pipe', '--collect', '--unit=' + unit,
                   '--working-directory=' + str(Path.cwd()), '--property=MemoryAccounting=yes',
                   f'--property=MemoryHigh={3 * MAX_BYTES // 4}', f'--property=MemoryMax={MAX_BYTES}',
                   '--property=MemorySwapMax=0', '--property=OOMPolicy=kill',
                   f'--property=RuntimeMaxSec={runtime_seconds}', '--property=TimeoutStopSec=2', '--property=KillMode=control-group',
                   '--property=TasksMax=128', '--property=CPUQuota=100%']
        for key in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
            command.append('--setenv=' + key + '=1')
        command += ['--setenv=PYTHONDONTWRITEBYTECODE=1', '--setenv=MPLCONFIGDIR=/tmp/aps-check-matplotlib',
                    str(Path(sys.executable).absolute()), str(Path(__file__).absolute())]
        if tutorial:
            command.append('--tutorial')
        command += ['--inside-unit', *arguments]
        return subprocess.run(command, check=False).returncode


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, ValueError) as error:
        print(str(error), file=sys.stderr)
        raise SystemExit(2)
