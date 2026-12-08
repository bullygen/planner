"""Trusted-node one-request CLI; the packet is signed and contains no host paths."""

import argparse
import json
import sys
from pathlib import Path

from aps_app.launcher.controller import Launcher
from aps_app.launcher.podman import PodmanDriver
from aps_app.launcher.policy import LaunchPolicy
from aps_app.launcher.protocol import load_key
from aps_app.launcher.store import LaunchStore
from planner.errors import PlannerError


def bounded_json(path, maximum):
    with path.open('rb') as stream:
        content = stream.read(maximum + 1)
    if len(content) > maximum:
        raise PlannerError('LAUNCH_REQUEST_TOO_LARGE', 'Файл превышает допустимый размер')
    return json.loads(content)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--policy', required=True, type=Path)
    parser.add_argument('--key-file', required=True, type=Path)
    parser.add_argument('--state', required=True, type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--packet', type=Path, help='Обработать один подписанный пакет')
    mode.add_argument('--listen', type=Path, help='Обслуживать coordinator через личный Unix-сокет')
    args = parser.parse_args()
    try:
        settings = bounded_json(args.policy, 1024**2)
        if settings.get('format_id') == 'aps-workspace-launch-policy-1.0':
            from aps_app.workspaces.launch import WorkspaceDriver, WorkspacePolicy
            policy, driver = WorkspacePolicy(settings), WorkspaceDriver()
        else:
            policy, driver = LaunchPolicy(settings), PodmanDriver()
        launcher = Launcher(policy, LaunchStore(args.state), driver, load_key(args.key_file))
        if args.listen is not None:
            from aps_app.launcher.socket_transport import listening
            with listening(args.listen, launcher) as server:
                server.serve_forever()
            return 0
        print(json.dumps(launcher.handle(bounded_json(args.packet, 65536)), ensure_ascii=False))
    except (PlannerError, OSError, ValueError, KeyError) as error:
        print(json.dumps({'error': getattr(error, 'code', '0593_LAUNCH_INVALID'), 'message': str(error)}, ensure_ascii=False), file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
