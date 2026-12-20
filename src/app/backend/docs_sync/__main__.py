"""Trusted sync-role entrypoint; no credentials are accepted in HTTP requests."""

import json
import signal
import threading
from pathlib import Path

from aps_app.adapters.cli import CommandParser
from aps_app.docs_sync.service import Documentation
from aps_app.docs_sync.sync import GitSynchronizer
from aps_app.jobs.job_manager import JobManager
from aps_app.projects.service import ProjectService
from planner.storage.local_project_store import ProjectStore


def main():
    parser = CommandParser(description=__doc__)
    parser.add_argument('--data', required=True, type=Path)
    parser.add_argument('--project')
    commands = parser.add_subparsers(dest='command', required=True)
    configure = commands.add_parser('configure')
    configure.add_argument('--url', required=True)
    configure.add_argument('--expected-revision', type=int, default=0)
    configure.add_argument('--allow-local', action='store_true', help='Explicit local Git remote for offline installations/tests')
    commands.add_parser('sync')
    worker = commands.add_parser('worker')
    worker.add_argument('--once', action='store_true')
    worker.add_argument('--interval', type=float, default=5.)
    args = parser.parse_args()
    if args.command != 'worker' and not args.project:
        parser.error('2564_DOC_SYNC_PROJECT_REQUIRED: --project is required for configure/sync')
    store = ProjectStore(args.data)
    jobs = JobManager(store)
    sync = GitSynchronizer(Documentation(ProjectService(jobs.queue.database, store, jobs=jobs)))
    if args.command == 'worker':
        if not 1 <= args.interval <= 300:
            parser.error('2563_DOC_SYNC_INTERVAL: --interval must be between 1 and 300 seconds')
        stopped = threading.Event()
        for signum in (signal.SIGTERM, signal.SIGINT):
            signal.signal(signum, lambda *_: stopped.set())
        while not stopped.is_set():
            pending = sync.pending()
            for project in pending:
                if stopped.is_set():
                    break
                print(json.dumps({'project_id': project, **sync.run(project)}, ensure_ascii=False), flush=True)
            if args.once:
                break
            stopped.wait(args.interval)
        return 0
    result = (sync.configure(args.project, args.url, expected_revision=args.expected_revision, allow_local=args.allow_local)
        if args.command == 'configure' else sync.run(args.project))
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result.get('sync_status', 'SYNCED') in {'SYNCED', 'EMPTY'} else 2


if __name__ == '__main__':
    raise SystemExit(main())
