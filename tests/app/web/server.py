"""Private installed-wheel HTTP + existing worker for the bounded browser route."""

import argparse
import asyncio
import json
import os
import socket
import subprocess
import sys
from pathlib import Path

import uvicorn
from aps_app.adapters.web.api import create_app
from sqlalchemy import URL


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--paired-submit', action='store_true', help='Admit the first two branch job requests together')
    parser.add_argument('--run-options', action='store_true')
    parser.add_argument('--no-worker', action='store_true')
    parser.add_argument('--offline-pool', action='store_true', help='Register the separate one-job process pool for scenario calculations')
    parser.add_argument('--script-environment', action='store_true')
    parser.add_argument('--docker-image', help='Publish the installed environment for a separate local Docker script worker')
    parser.add_argument('--resume-chat', action='store_true', help='Reopen an existing real browser chat fixture')
    parser.add_argument('--resume-hosted', action='store_true', help='Reopen the completed code-server/worker fixture')
    parser.add_argument('--ready-file', type=Path, help='Write this invocation’s loopback URL to a private file')
    parser.add_argument('--resume', action='store_true', help='Resume this fixture database without changing accounts, environments or policy')
    args = parser.parse_args()
    if args.docker_image:
        if not args.no_worker or args.script_environment:
            parser.error('Use --docker-image with --no-worker, without the simulated script environment')
        os.environ['APS_SCRIPT_EXECUTOR'] = 'docker'
    args.output.mkdir(parents=True, exist_ok=True)
    if args.resume_chat:
        if not (args.output / 'chat-answered.json').is_file():
            raise RuntimeError('No persisted browser chat to restore')
        args.resume = True
    if args.resume_hosted:
        report = json.loads((args.output / 'report.json').read_text())
        if report.get('status') != 'PASS' or not report.get('queue_survived_editor'):
            raise RuntimeError('Resume requires a completed hosted-IDE job')
        args.resume = True
    if args.resume and not (args.output / 'data/system/jobs.sqlite').is_file():
        raise RuntimeError('Resume requires the existing fixture database')
    os.environ['APS_DATABASE_URL'] = str(URL.create('sqlite', database=str((args.output / 'data/system/jobs.sqlite').absolute())))
    app = create_app(args.output / 'data', allow_insecure_lan=True, allowed_hosts=['127.0.0.1'], authentication_mode='password')
    if args.paired_submit:
        pair = asyncio.Barrier(2)
        arrived = 0

        @app.middleware('http')
        async def admit_pair(request, call_next):
            nonlocal arrived
            if request.method == 'POST' and request.url.path.endswith('/branches/work/jobs') and arrived < 2:
                arrived += 1
                await asyncio.wait_for(pair.wait(), timeout=12)
            return await call_next(request)
    if not args.resume:
        app.state.auth.create_user('route-owner', 'bounded-browser-route-password', 'admin', bootstrap=True)
        app.state.auth.create_user('route-other', 'bounded-browser-route-password', 'viewer')
    if (args.script_environment or args.docker_image) and not (args.output / 'script-environment.json').exists():
        from aps_app.projects.catalogue.manifest import export_environment
        from aps_app.projects.catalogue.store import EnvironmentStore

        from planner import MissionPlanner
        from planner.domain import MissionProject
        with MissionPlanner(MissionProject(name='script-catalogue'), artifact_store=app.state.store) as planner:
            manifest = export_environment(planner=planner, image_ref=args.docker_image or 'example.invalid/aps@sha256:' + 'a' * 64)
        EnvironmentStore(app.state.jobs.queue.database).publish('docker-local' if args.docker_image else 'browser-script', manifest)
        app.state.jobs.queue.resources.configure_pool('scripts', executor='docker' if args.docker_image else 'podman',
            capacity={'cpu_count': 1, 'rss_bytes': (1024 if args.docker_image else 512) * 1024**2, 'max_jobs': 1})
        if not args.no_worker or args.resume_hosted:
            app.state.jobs.queue.resources.configure_pool('browser-process', executor='process',
                capacity={'cpu_count': 1, 'rss_bytes': 512 * 1024**2, 'max_jobs': 1})
        (args.output / 'script-environment.json').write_text(json.dumps(manifest))
    if args.offline_pool and not args.resume:
        app.state.jobs.queue.resources.configure_pool('scenario-process',executor='process',
            capacity={'cpu_count':1,'rss_bytes':620000000,'max_jobs':1})
    if args.run_options and not args.resume:
        from copy import deepcopy

        from aps_app.projects.catalogue.manifest import export_environment
        from aps_app.projects.catalogue.store import EnvironmentStore
        from aps_app.jobs.execution.environment import environment_digest
        from aps_app.jobs.queue.resource_policy import policy_status, update_policy

        from planner import MissionPlanner
        from planner.domain import MissionProject
        from planner.storage.local_project_store import digest

        with MissionPlanner(MissionProject(name='browser-options'), plugins=app.state.jobs.registry.application_plugins(),
                artifact_store=app.state.store) as planner:
            manifest = export_environment(planner=planner)
        registry = EnvironmentStore(app.state.jobs.queue.database)
        registry.publish('browser-current', manifest, label='Проверенное окружение')
        registry.publish('disabled', manifest, label='Отключённое окружение', enabled=False)
        foreign = deepcopy(manifest)
        foreign['software']['packages']['not-installed-test-package'] = '1.0'
        foreign['engine_digest'] = environment_digest(foreign['software'], foreign['executor'])
        foreign['digest'] = digest({key: value for key, value in foreign.items() if key != 'digest'})
        registry.publish('foreign', foreign, label='Другой runtime')
        status = policy_status(app.state.store.root)
        policies = status['policies']
        policies['worker'] = {'wall_time_s': 30, 'cpu_time_s': 30, 'rss_bytes': 512 * 1024**2,
                              'cpu_count': 1, 'simulator_calls': 20, 'cancel_grace_s': 2}
        update_policy(app.state.store.root, policies, status['revision'])
    worker = None if args.no_worker else subprocess.Popen([sys.executable, '-I', '-c',
        'import sys; from aps_app.jobs.worker import run_worker; run_worker(sys.argv[1], pool_id=sys.argv[2] or None)',
        str(app.state.store.root), 'browser-process' if args.script_environment else ''])
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        listener.listen(128)
        url = 'http://127.0.0.1:' + str(listener.getsockname()[1])
        (args.ready_file or args.output / 'server.json').write_text(json.dumps({'url': url}) + '\n')
        server = uvicorn.Server(uvicorn.Config(app, log_level='warning', timeout_graceful_shutdown=2))
        try:
            server.run(sockets=[listener])
        finally:
            if worker is not None:
                worker.terminate()
                try:
                    worker.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    worker.kill()
                    worker.wait()


if __name__ == '__main__':
    main()
