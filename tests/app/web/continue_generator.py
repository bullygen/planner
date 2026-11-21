"""Finish the exact queued browser job with its API stopped, inside local_check."""

import json
import socket
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit


def main(output):
    queued = json.loads((output / 'queued.json').read_text())
    server = json.loads((output / 'server.json').read_text())
    address = urlsplit(server.get('api_loopback', server['url']))
    assert address.hostname == '127.0.0.1' and address.port
    try:
        with socket.create_connection((address.hostname, address.port), timeout=1):
            raise RuntimeError('The original API still accepts connections')
    except ConnectionRefusedError:
        pass

    def status():
        with sqlite3.connect('file:' + str((output / 'data/system/jobs.sqlite').resolve()) + '?mode=ro', uri=True) as connection:
            return connection.execute('SELECT status FROM jobs WHERE id=?', (queued['job_id'],)).fetchone()[0]
    before = status()
    assert before in {'QUEUED', 'WAITING_RESOURCE'}, before
    started = time.monotonic()
    subprocess.run([sys.executable, '-I', 'tests/app/web/script_worker.py', '--output', str(output), '--job', queued['job_id'],
        '--output-name', 'project'], check=True)
    assert status() == 'COMPLETE'
    report = {'status': 'PASS', 'phase': 'worker_after_browser_and_api_closed', 'job_id': queued['job_id'],
        'before': before, 'after': 'COMPLETE', 'elapsed_s': time.monotonic() - started,
        'container_transport': 'MOCKED_PROTOCOL_FIXTURE', 'scientific_acceptance': False, 'target_acceptance': False}
    (output / 'continuation.json').write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report))


if __name__ == '__main__':
    main(Path(sys.argv[1]))
