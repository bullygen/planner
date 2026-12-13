"""Read enforced limits and process identity from Linux, never from requested argv."""

from pathlib import Path

from planner.errors import PlannerError


def cgroup_path(pid, *, proc=Path('/proc'), cgroups=Path('/sys/fs/cgroup')):
    line = next((line for line in (proc / str(pid) / 'cgroup').read_text().splitlines() if line.startswith('0::/')), None)
    if line is None or '..' in Path(line[3:]).parts:
        raise PlannerError('LAUNCH_CGROUP_INVALID', 'Нужен настоящий путь cgroup v2')
    root = cgroups / line[3:].lstrip('/')
    if root == cgroups or not root.resolve().is_relative_to(cgroups.resolve()):
        raise PlannerError('LAUNCH_CGROUP_INVALID', 'Нельзя использовать корневую cgroup хоста')
    return root


def read_limits(root, limits):
    try:
        memory, swap, pids = [int((root / name).read_text().strip()) for name in ('memory.max', 'memory.swap.max', 'pids.max')]
        quota, period = [int(value) for value in (root / 'cpu.max').read_text().split()]
        if not (0 < memory <= limits['rss_bytes'] and swap == 0 and 0 < pids <= limits['pids']
                and quota > 0 and period > 0 and quota <= limits['cpu_count'] * period):
            raise ValueError('limits not enforced')
    except (OSError, ValueError) as error:
        raise PlannerError('LAUNCH_LIMITS_UNCONFIRMED', 'Ядро не подтвердило hard CPU/RAM/swap/PID limits') from error
    return {'memory_max': memory, 'memory_swap_max': swap, 'pids_max': pids,
        'cpu_quota_us': quota, 'cpu_period_us': period}


def inspect_kernel(pid, limits, *, docker=False):
    if type(pid) is not int or pid <= 1:
        raise PlannerError('LAUNCH_PID_INVALID', 'Нет подтверждённого PID контейнера')
    try:
        process = Path('/proc') / str(pid)
        start_ticks = int((process / 'stat').read_text().rsplit(')', 1)[1].split()[19])
        root = cgroup_path(pid)
        namespaces = {}
        for name in (('pid', 'mnt', 'net', 'ipc', 'uts') if docker else ('pid', 'user', 'mnt', 'net')):
            current, child = Path('/proc/self/ns') / name, process / 'ns' / name
            if current.stat().st_ino == child.stat().st_ino:
                raise PlannerError('LAUNCH_NAMESPACE_UNCONFIRMED', f'Контейнер разделяет namespace хоста: {name}')
            namespaces[name] = child.stat().st_ino
        status = dict(line.split(':', 1) for line in (process / 'status').read_text().splitlines() if ':' in line)
        if docker:
            import os
            if os.getuid() == 0 or set(status['Uid'].split()) != {str(os.getuid())} or int(status['Seccomp']) != 2:
                raise PlannerError('LAUNCH_PRIVILEGES_UNCONFIRMED', 'Проверьте UID и профиль seccomp контейнера Docker')
        if status.get('NoNewPrivs', '').strip() != '1' or int(status['CapEff'].strip(), 16) != 0 or int(status['CapBnd'].strip(), 16) != 0:
            raise PlannerError('LAUNCH_PRIVILEGES_UNCONFIRMED', 'Не подтверждены no-new-privileges и drop capabilities')
        result = {'method': 'linux-cgroup-v2-proc', 'pid': pid, 'start_ticks': start_ticks,
            'boot_id': Path('/proc/sys/kernel/random/boot_id').read_text().strip(),
            'cgroup': str(root), 'namespaces': namespaces, 'limits': read_limits(root, limits)}
        if int((process / 'stat').read_text().rsplit(')', 1)[1].split()[19]) != start_ticks or cgroup_path(pid) != root:
            raise PlannerError('LAUNCH_PID_CHANGED', 'Процесс изменился во время проверки')
        return result
    except PlannerError:
        raise
    except (OSError, ValueError, KeyError, IndexError) as error:
        raise PlannerError('LAUNCH_KERNEL_UNCONFIRMED', 'Не удалось проверить изоляцию процесса') from error


def stopped_cgroup(proof):
    """An absent old cgroup or populated=0 proves all descendants left it."""
    boot = Path('/proc/sys/kernel/random/boot_id').read_text().strip()
    if proof['boot_id'] != boot:
        return {'method': 'host-reboot', 'previous_boot_id': proof['boot_id'], 'boot_id': boot}
    root = Path(proof['cgroup'])
    if not root.is_relative_to('/sys/fs/cgroup') or root == Path('/sys/fs/cgroup'):
        raise PlannerError('LAUNCH_CGROUP_INVALID', 'Ledger содержит некорректную cgroup')
    try:
        events = dict(line.split() for line in (root / 'cgroup.events').read_text().splitlines())
    except FileNotFoundError:
        if root.exists():
            raise PlannerError('LAUNCH_STOP_UNCONFIRMED', 'Не удалось прочесть состояние cgroup') from None
        return {'method': 'cgroup-removed', 'boot_id': boot}
    if events.get('populated') != '0':
        raise PlannerError('LAUNCH_STOP_UNCONFIRMED', 'В cgroup ещё есть процессы; ресурсы удерживаются')
    return {'method': 'cgroup-empty', 'boot_id': boot}


def read_usage(proof):
    """Observed kernel counters; an already removed cgroup has no final sample."""
    root = Path(proof['cgroup'])
    if not root.is_relative_to('/sys/fs/cgroup') or root == Path('/sys/fs/cgroup'):
        raise PlannerError('LAUNCH_CGROUP_INVALID', 'Ledger содержит некорректную cgroup')
    if proof['boot_id'] != Path('/proc/sys/kernel/random/boot_id').read_text().strip():
        return None
    try:
        cpu = dict(line.split() for line in (root / 'cpu.stat').read_text().splitlines())
        events = dict(line.split() for line in (root / 'memory.events').read_text().splitlines())
        return {'cpu_time_s': int(cpu['usage_usec']) / 1000000,
                'memory_peak_bytes': int((root / 'memory.peak').read_text()),
                'processes': int((root / 'pids.current').read_text()), 'oom_kill': int(events['oom_kill'])}
    except FileNotFoundError:
        if not root.exists():
            return None
        raise PlannerError('LAUNCH_USAGE_UNCONFIRMED', 'Не удалось прочесть счётчики живой cgroup') from None
    except (OSError, ValueError, KeyError) as error:
        raise PlannerError('LAUNCH_USAGE_UNCONFIRMED', 'Некорректные счётчики cgroup') from error
