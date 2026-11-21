"""Run a small contract suite in a private PostgreSQL cluster inside local_check.

No host installation, sudo, TCP listener or existing database is used. PostgreSQL
and pytest remain in the same cgroup and are stopped before this command exits.
"""

import argparse
import getpass
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlencode

ROOT = Path(__file__).resolve().parents[2]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--distribution', type=Path, required=True)
    parser.add_argument('--output', type=Path, help='Optionally retain the PostgreSQL logs and test results')
    parser.add_argument('--test-mode', choices=('source', 'installed'), default='source')
    parser.add_argument('tests', nargs='*', default=['tests/app/server/test_queue_store.py'])
    args = parser.parse_args()
    prefix = args.distribution.resolve()
    binary = prefix / 'usr/lib/postgresql/16/bin'
    group = Path('/proc/self/cgroup').read_text()
    assert 'aps-local-check-' in group, 'Run through scripts/local_check.py'
    env = dict(os.environ, LD_LIBRARY_PATH=str(prefix / 'usr/lib/x86_64-linux-gnu'),
               PYTHONPATH=str(ROOT / 'src/app/backend') if args.test_mode == 'source' else '')
    with tempfile.TemporaryDirectory(prefix='aps-postgres-') as temporary:
        temporary = Path(temporary)
        output = args.output.resolve() if args.output else temporary
        output.mkdir(parents=True, exist_ok=True)
        data, socket = temporary / 'data', temporary / 'socket'
        socket.mkdir(mode=0o700)
        with (output / 'initdb.log').open('w') as log:
            subprocess.run([str(binary / 'initdb'), '-D', str(data), '-L', str(prefix / 'usr/share/postgresql/16'),
                            '--no-locale', '--encoding=UTF8', '--auth-local=trust', '--auth-host=reject'],
                           env=env, stdout=log, stderr=subprocess.STDOUT, check=True)
        configuration = data / 'postgresql.conf'
        with configuration.open('a') as stream:
            stream.write("\nlisten_addresses = ''\nshared_buffers = '16MB'\nwork_mem = '1MB'\n"
                         "maintenance_work_mem = '16MB'\nmax_connections = 20\nmax_worker_processes = 0\n"
                         "max_parallel_workers = 0\nautovacuum = off\njit = off\nmax_wal_senders = 0\n"
                         "unix_socket_permissions = 0700\n")
            stream.write("unix_socket_directories = '" + str(socket).replace("'", "''") + "'\n")
            stream.write("dynamic_library_path = '" + str(prefix / 'usr/lib/postgresql/16/lib').replace("'", "''") + "'\n")
        try:
            subprocess.run([str(binary / 'pg_ctl'), '-D', str(data), '-l', str(output / 'postgres.log'),
                            '-w', '-t', '10', 'start'], env=env, check=True)
            pid = int((data / 'postmaster.pid').read_text().splitlines()[0])
            assert Path(f'/proc/{pid}/cgroup').read_text() == group, 'PostgreSQL escaped the bounded check'
            version = subprocess.check_output([str(binary / 'postgres'), '--version'], env=env, text=True).strip()
            env['APS_TEST_DATABASE_URL'] = 'postgresql+psycopg://' + getpass.getuser() + '@/postgres?' + urlencode({'host': str(socket)})
            print(version, flush=True)
            recording = ['--junitxml=' + str(output/'tests.xml')] if args.output else []
            result = subprocess.run([sys.executable, '-I', '-m', 'pytest', '-c', 'pytest-app.ini', '-o',
                                    'pythonpath=. src/app/backend' if args.test_mode == 'source' else 'pythonpath=.', '-q', '-p', 'no:cacheprovider',
                                    '--basetemp', str(temporary/'pytest'), *args.tests, *recording], cwd=ROOT, env=env, check=False)
            if args.output:
                with (binary / 'postgres').open('rb') as stream:
                    digest = hashlib.file_digest(stream, 'sha256').hexdigest()
                report = {'postgres': version, 'binary_sha256': digest, 'same_cgroup': True,
                          'tcp_listener': False, 'tests': args.tests, 'exit_code': result.returncode,
                          'scope': 'local repository contract; not target-server acceptance'}
                (output / 'receipt.json').write_text(json.dumps(report, indent=2) + '\n')
            raise SystemExit(result.returncode)
        finally:
            if (data / 'postmaster.pid').exists():
                subprocess.run([str(binary / 'pg_ctl'), '-D', str(data), '-w', '-t', '10',
                                '-m', 'immediate', 'stop'], env=env, check=True)


if __name__ == '__main__':
    main()
