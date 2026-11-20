"""Private installed-wheel HTTP + existing worker for the bounded browser route."""

import argparse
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
    parser.add_argument('--run-options', action='store_true')
    parser.add_argument('--no-worker', action='store_true')
    parser.add_argument('--script-environment', action='store_true')
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    os.environ['APS_DATABASE_URL'] = str(URL.create('sqlite', database=str((args.output / 'data/system/jobs.sqlite').absolute())))
    app = create_app(args.output / 'data', allow_insecure_lan=True, allowed_hosts=['127.0.0.1'], authentication_mode='password')
    app.state.auth.create_user('route-owner', 'bounded-browser-route-password', 'admin', bootstrap=True)
    app.state.auth.create_user('route-other', 'bounded-browser-route-password', 'viewer')
    if args.script_environment:
        from aps_app.catalogue.manifest import export_environment
        from aps_app.catalogue.store import EnvironmentStore

        from planner import MissionPlanner
        from planner.domain import MissionProject
        with MissionPlanner(MissionProject(name='script-catalogue'), artifact_store=app.state.store) as planner:
            manifest = export_environment(planner=planner, image_ref='example.invalid/aps@sha256:' + 'a' * 64)
        EnvironmentStore(app.state.jobs.queue.database).publish('browser-script', manifest)
        app.state.jobs.queue.resources.configure_pool('scripts', executor='podman',
            capacity={'cpu_count': 1, 'rss_bytes': 512 * 1024**2, 'max_jobs': 1})
        (args.output / 'script-environment.json').write_text(json.dumps(manifest))
    if args.run_options:
        from copy import deepcopy

        from aps_app.catalogue.manifest import export_environment
        from aps_app.catalogue.store import EnvironmentStore
        from aps_app.jobs.environment import environment_digest
        from aps_app.jobs.resource_policy import policy_status, update_policy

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
        'import sys; from aps_app.jobs.worker import run_worker; run_worker(sys.argv[1])', str(app.state.store.root)])
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        listener.listen(128)
        url = 'http://127.0.0.1:' + str(listener.getsockname()[1])
        (args.output / 'server.json').write_text(json.dumps({'url': url}) + '\n')
        server = uvicorn.Server(uvicorn.Config(app, log_level='warning'))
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
