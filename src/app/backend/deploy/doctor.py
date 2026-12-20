"""Read host prerequisites without sudo, daemon startup or changes to host policy.

This standalone module is usable before installing the application wheel.
Successful prerequisites still require actual container/cgroup/network probes.
"""

import argparse
import fcntl
import getpass
import json
import os
import platform
import re
import shutil
import subprocess
import tempfile
from pathlib import Path


def _ranges(path, username, uid):
    try:
        rows = Path(path).read_text().splitlines()
    except OSError:
        return []
    result = []
    for row in rows:
        fields = row.split(':')
        if len(fields) == 3 and fields[0] in {username, str(uid)}:
            try:
                start, size = int(fields[1]), int(fields[2])
                if start >= 0 and size > 0:
                    result.append({'start': start, 'size': size})
            except ValueError:
                continue
    return result


def _probe(command, timeout=5):
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=timeout, check=False)
        return {'exit_code': result.returncode, 'message': (result.stdout or result.stderr).strip()[:512]}
    except (OSError, subprocess.TimeoutExpired) as error:
        return {'exit_code': None, 'message': str(error)[:512]}


def _mapping(command, name, host_id):
    probe = _probe([command, 'unshare', 'cat', '/proc/self/' + name])
    try:
        ranges = [tuple(map(int, line.split())) for line in probe['message'].splitlines()]
        return {'probe': probe, 'valid': probe['exit_code'] == 0 and
                any(first <= 0 < first + count and host - first == host_id for first, host, count in ranges)
                and any(first > 0 and count > 0 for first, _, count in ranges)}
    except (ValueError, TypeError):
        return {'probe': probe, 'valid': False}


def storage_probe(directory):
    """Exercise the requested filesystem using a temporary private directory."""
    try:
        with tempfile.TemporaryDirectory(prefix='.aps-preflight-', dir=directory) as work:
            source, target = Path(work)/'pending', Path(work)/'ready'
            with source.open('xb') as locked, source.open('rb') as other:
                fcntl.flock(locked, fcntl.LOCK_EX | fcntl.LOCK_NB)
                try:
                    fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    return {'ok': False, 'reason': 'overlapping_exclusive_locks'}
                except BlockingIOError:
                    pass
                locked.write(b'aps-storage'); locked.flush(); os.fsync(locked.fileno())
                os.replace(source, target)
            return {'ok': target.read_bytes() == b'aps-storage', 'filesystem': str(Path(directory).resolve())}
    except OSError as exc:
        return {'ok': False, 'reason': str(exc)}


def probe_limits(podman, image):
    """Read kernel-enforced limits in a disposable container of a locally pinned image."""
    if not re.fullmatch(r'(?:sha256:)?[0-9a-f]{64}', image):
        raise ValueError('0379_ENVIRONMENT_IMAGE_INVALID: Укажите полный локальный ID образа из podman image inspect')
    command = [podman]
    parent = next((line[3:] for line in Path('/proc/self/cgroup').read_text().splitlines()
                   if line.startswith('0::')), '')
    control = []
    if '/aps-local-check-' in parent:
        command.append('--cgroup-manager=cgroupfs')
        control.append('--cgroup-parent=' + parent)
    files = ('memory.max', 'memory.swap.max', 'cpu.max', 'pids.max')
    with tempfile.TemporaryDirectory(prefix='aps-probe-') as work:
        cidfile = Path(work) / 'container-id'
        try:
            result = _probe([*command, 'run', '--rm', '--pull=never', '--network=none', '--read-only',
                '--cap-drop=all', '--security-opt=no-new-privileges', '--cgroupns=private', *control,
                '--memory=64m', '--memory-swap=64m', '--cpus=0.5', '--pids-limit=16', '--timeout=8',
                '--user=65534:65534', '--cidfile', str(cidfile), '--entrypoint=/bin/cat', image,
                *['/sys/fs/cgroup/' + name for name in files]], timeout=15)
        finally:
            if cidfile.is_file():
                cid = cidfile.read_text().strip()
                if re.fullmatch('[0-9a-f]{64}', cid):
                    _probe([*command, 'rm', '--force', '--ignore', cid])
    values = dict(zip(files, result['message'].splitlines())) if result['exit_code'] == 0 else {}
    cpu = values.get('cpu.max', '').split()
    ok = (values.get('memory.max') == str(64 * 1024**2) and values.get('memory.swap.max') == '0'
          and values.get('pids.max') == '16' and len(cpu) == 2 and all(n.isdecimal() for n in cpu)
          and int(cpu[0]) > 0 and 2 * int(cpu[0]) == int(cpu[1]))
    return {'ok': ok, 'image': image, 'probe': result, 'kernel': values}


def inspect_host(profile='local', *, runtime=False, data_dir=None, probe_image=None):
    uid, username = os.geteuid(), getpass.getuser()
    commands = {name: shutil.which(name) for name in ('podman', 'newuidmap', 'newgidmap', 'unshare', 'systemctl')}
    namespaces = _probe([commands['unshare'], '--user', '--map-root-user', 'true']) if commands['unshare'] else {'exit_code': None}
    systemd = _probe([commands['systemctl'], '--user', 'is-system-running']) if commands['systemctl'] else {'exit_code': None}
    subuid, subgid = _ranges('/etc/subuid', username, uid), _ranges('/etc/subgid', username, uid)
    checks = {'linux': platform.system() == 'Linux', 'non_root_user': uid != 0,
        'podman_binary': commands['podman'] is not None, 'uid_map_helper': commands['newuidmap'] is not None,
        'gid_map_helper': commands['newgidmap'] is not None, 'subuid_range': bool(subuid), 'subgid_range': bool(subgid),
        'cgroup_v2': Path('/sys/fs/cgroup/cgroup.controllers').is_file(),
        'generic_user_namespace_probe': namespaces['exit_code'] == 0,
        'user_systemd': systemd.get('message') in {'running', 'degraded'}}
    observed = {}
    if data_dir is not None:
        observed['storage'] = storage_probe(data_dir)
        checks['storage_lock_and_rename'] = observed['storage']['ok']
    if runtime and commands['podman']:
        binary = commands['podman']
        observed['rootless'] = _probe([binary, 'info', '--format', '{{.Host.Security.Rootless}}'])
        checks['rootless_engine'] = observed['rootless'] == {'exit_code': 0, 'message': 'true'}
        for name, host_id in [('uid_map', uid), ('gid_map', os.getegid())]:
            observed[name] = _mapping(binary, name, host_id)
            checks['podman_' + name] = observed[name]['valid']
    missing = [name for name, passed in checks.items() if not passed and name != 'generic_user_namespace_probe']
    if not checks['generic_user_namespace_probe'] and not (
            checks.get('podman_uid_map') and checks.get('podman_gid_map')):
        missing.append('generic_user_namespace_probe')
    untested = ['delegated hard CPU/RAM/PID limits', 'rootless networking', 'images and scientific inputs',
                'GPU/CDI', 'TLS/ports', 'logout/reboot']
    started = False
    if probe_image and not missing and runtime:
        probe = probe_limits(commands['podman'], probe_image)
        observed['container_limits'] = probe
        checks['container_limits'] = probe['ok']
        started = True if probe['probe']['exit_code'] == 0 else None
        untested.remove('delegated hard CPU/RAM/PID limits')
        if not probe['ok']:
            missing.append('container_limits')
    if not runtime or not commands['podman']:
        untested.append('Podman-specific namespace mapping')
    if data_dir is None:
        untested.append('storage locks/atomic rename')
    return {'format_id': 'aps-host-preflight-1.0', 'profile': profile,
        'status': 'HOST_PREREQUISITE_MISSING' if missing else 'RUNTIME_PROBE_REQUIRED',
        'ready': False, 'checks': checks, 'missing': missing,
        'versions': {'podman': _probe([commands['podman'], '--version']) if commands['podman'] else None},
        'user_namespace_probe': namespaces, 'user_systemd_probe': systemd,
        'runtime_probes': observed, 'not_probed': untested,
        'host_policy_changed': False, 'containers_started': started}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--profile', choices=('local', 'server'), default='local')
    parser.add_argument('--output', type=Path)
    parser.add_argument('--runtime', action='store_true', help='Read actual Podman rootless mode and both namespace maps')
    parser.add_argument('--probe-image', help='Read hard limits inside this locally installed immutable image (requires /bin/cat)')
    parser.add_argument('--data-dir', type=Path, help='Existing storage directory for a transient lock/rename probe')
    args = parser.parse_args()
    if args.probe_image and not re.fullmatch(r'(?:sha256:)?[0-9a-f]{64}', args.probe_image):
        parser.error('0379_ENVIRONMENT_IMAGE_INVALID: --probe-image requires a full local image ID')
    report = inspect_host(args.profile, runtime=args.runtime or bool(args.probe_image),
                          data_dir=args.data_dir, probe_image=args.probe_image)
    encoded = json.dumps(report, ensure_ascii=False, indent=2) + '\n'
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(encoded)
    print(encoded, end='')
    return 0 if report['ready'] else 2


if __name__ == '__main__':
    raise SystemExit(main())
