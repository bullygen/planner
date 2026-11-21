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


def _probe(command):
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=5, check=False)
        return {'exit_code': result.returncode, 'message': (result.stdout or result.stderr).strip()[:512]}
    except (OSError, subprocess.TimeoutExpired):
        return {'exit_code': None, 'message': 'not_available'}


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


def inspect_host(profile='local', *, runtime=False, data_dir=None):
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
        'host_policy_changed': False, 'containers_started': False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--profile', choices=('local', 'server'), default='local')
    parser.add_argument('--output', type=Path)
    parser.add_argument('--runtime', action='store_true', help='Read actual Podman rootless mode and both namespace maps')
    parser.add_argument('--data-dir', type=Path, help='Existing storage directory for a transient lock/rename probe')
    args = parser.parse_args()
    report = inspect_host(args.profile, runtime=args.runtime, data_dir=args.data_dir)
    encoded = json.dumps(report, ensure_ascii=False, indent=2) + '\n'
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(encoded)
    print(encoded, end='')
    return 0 if report['ready'] else 2


if __name__ == '__main__':
    raise SystemExit(main())
