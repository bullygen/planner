"""Only stdlib until the host verifies this container and opens its read-only gate."""

import argparse
import json
import os
import stat
import sys
import time
from pathlib import Path

GATE = '.aps-launch-gate.json'


def wait_for_gate(directory, identity, timeout):
    path = Path(directory) / GATE
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        except FileNotFoundError:
            time.sleep(min(.05, max(0., deadline - time.monotonic())))
            continue
        with os.fdopen(descriptor, 'rb') as stream:
            mode = os.fstat(stream.fileno())
            if not stat.S_ISREG(mode.st_mode) or mode.st_size > 4096:
                raise RuntimeError('Invalid execution gate')
            gate = json.loads(stream.read(4097))
        if gate != {'format_id': 'aps-launch-gate-1.0', 'identity': identity}:
            raise RuntimeError('Execution gate belongs to another attempt')
        return
    raise TimeoutError('Host did not authorize execution before the deadline')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--identity', required=True)
    parser.add_argument('--input', required=True, type=Path)
    parser.add_argument('--work', required=True, type=Path)
    parser.add_argument('--timeout', required=True, type=int)
    args = parser.parse_args()
    wait_for_gate(args.input, args.identity, args.timeout)
    os.execv(sys.executable, [sys.executable, '-I', '-B', '-m', 'aps_app.jobs.offline_process',
        '--input', str(args.input), '--work', str(args.work), '--launcher-identity', args.identity])


if __name__ == '__main__':
    main()
