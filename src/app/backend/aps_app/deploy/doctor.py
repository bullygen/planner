"""Read host prerequisites without sudo, daemon startup or changes to host policy.

This standalone module is usable before installing the application wheel.
Successful prerequisites still require actual container/cgroup/network probes.
"""

import argparse
import getpass
import json
import os
import platform
import shutil
import subprocess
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


def inspect_host(profile='local'):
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
    missing = [name for name, passed in checks.items() if not passed]
    return {'format_id': 'aps-host-preflight-1.0', 'profile': profile,
        'status': 'HOST_PREREQUISITE_MISSING' if missing else 'RUNTIME_PROBE_REQUIRED',
        'ready': False, 'checks': checks, 'missing': missing,
        'versions': {'podman': _probe([commands['podman'], '--version']) if commands['podman'] else None},
        'user_namespace_probe': namespaces, 'user_systemd_probe': systemd,
        'not_probed': ['Podman-specific namespace mapping', 'delegated hard CPU/RAM/PID limits', 'rootless networking', 'storage locks/atomic rename',
                       'images and scientific inputs', 'GPU/CDI', 'TLS/ports', 'logout/reboot'],
        'host_policy_changed': False, 'containers_started': False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--profile', choices=('local', 'server'), default='local')
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    report = inspect_host(args.profile)
    encoded = json.dumps(report, ensure_ascii=False, indent=2) + '\n'
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(encoded)
    print(encoded, end='')
    return 0 if report['ready'] else 2


if __name__ == '__main__':
    raise SystemExit(main())
