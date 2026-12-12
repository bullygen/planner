"""Bounded browser fixture: real script child, explicit fake container transport."""

import argparse
import json
import os
import sys
from pathlib import Path
from unittest.mock import patch

from aps_app.jobs.offline.container_executor import ContainerExecutor
from aps_app.jobs.job_manager import JobManager
from aps_app.jobs.worker import supervise_job
from aps_app.launcher.controller import Launcher
from aps_app.launcher.policy import LaunchPolicy
from aps_app.launcher.store import LaunchStore

from planner.storage.local_project_store import ProjectStore

# Fixture helpers only; app and planner imports stay in their installed wheels.
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from tests.app.server.test_scripts import ScriptRuntime


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--job', required=True)
    parser.add_argument('--output-name', default='answer')
    args = parser.parse_args()
    from sqlalchemy import URL
    os.environ['APS_DATABASE_URL'] = str(URL.create('sqlite', database=str((args.output/'data/system/jobs.sqlite').resolve())))
    store = ProjectStore(args.output / 'data')
    jobs = JobManager(store)
    job = jobs.claim(job_id=args.job, pool_id='scripts', executor='podman')
    if job is None:
        raise RuntimeError('Script job was not claimed')
    manifest = json.loads((args.output / 'script-environment.json').read_text())
    policy = LaunchPolicy({'format_id': 'aps-launch-policy-1.0', 'volumes_root': str((args.output / 'volumes').absolute()),
        'images': {manifest['digest']: manifest['image_ref']}, 'profiles': {'cpu': {'cpu_count': 1,
            'rss_bytes': 512 * 1024**2, 'pids': 128, 'wall_time_s': 60, 'tmpfs_bytes': 64 * 1024**2}}})
    runtime = ScriptRuntime()
    executor = ContainerExecutor(Launcher(policy, LaunchStore(args.output / 'launcher'), runtime, b'fixture-key' * 4), profile_id='cpu')
    with patch('aps_app.jobs.offline.isolation.validate_container', lambda *_: None):
        supervise_job(store, jobs, job, executor='podman', container_executor=executor)
    final = jobs.get(job['id'])
    if final['status'] != 'COMPLETE':
        raise RuntimeError(f"Script job {job['id']} finished with {final['status']}: {final.get('error')}")
    result = store.open(job['project_id']).get_item(final['result_name'])
    payload = json.loads(store.read_artifact(job['project_id'], result.artifacts[args.output_name]))
    (args.output / 'script-worker.json').write_text(json.dumps({'status': 'PASS', 'output': payload,
        'starts': runtime.starts, 'container_acceptance': False}, indent=2))


if __name__ == '__main__':
    main()
