"""Run one previously unstarted job after the bounded browser/API phase exited.

The complete numerical worker runs in this one new local_check cgroup. This
does not resume an interrupted calculation or extend any job's time limit.
"""

import argparse
import json
import os
import time
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.engine import URL
from aps_app.db.schema import workspaces
from aps_app.jobs.job_manager import JobManager
from aps_app.jobs.worker import run_worker
from aps_app.projects.service import ProjectService
from aps_app.workspaces.service import Workspaces
from planner.storage.local_project_store import ProjectStore


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--control-log', type=Path, required=True)
    args = parser.parse_args()
    assert 'aps-local-check-' in Path('/proc/self/cgroup').read_text()
    assert 'Finished with result: success' in args.control_log.read_text(), 'Control phase must be terminal and successful'
    started = time.monotonic()
    report = json.loads((args.output / 'control-report.json').read_text())
    assert report['status'] == 'QUEUED' and report['editor_closed'] and not report['worker_started'] and report['errors'] == []
    source = json.loads((args.output / 'accepted-source.json').read_text())
    data = args.output.resolve() / 'data'
    database = data / 'system/jobs.sqlite'
    assert database.is_file()
    os.environ['APS_DATABASE_URL'] = URL.create('sqlite', database=str(database)).render_as_string(hide_password=False)
    store = ProjectStore(data)
    jobs = JobManager(store)
    before = jobs.get(report['job_id'])
    assert before['status'] == 'QUEUED', 'Do not restart a previously running or completed computation'
    run_worker(data, once=True, job_id=report['job_id'])
    assert jobs.get(report['job_id'])['status'] == 'COMPLETE'
    service = Workspaces(ProjectService(jobs.queue.database, store, jobs=jobs))
    with service.database.transaction() as connection:
        actor = connection.execute(select(workspaces.c.user_id).where(workspaces.c.id == report['workspace_id'])).scalar_one()
    result = service.job(report['project_id'], actor, report['workspace_id'], report['job_id'], result=True)
    assert set(result['result']['data']['steps']) == set(source['entity']['steps'])
    assert all(step['status'] == 'COMPLETE' for step in result['result']['data']['steps'].values())
    provenance = result['manifest']['provenance']['experiment_revision']
    assert provenance['workspace']['source_hash'] == source['bundle_hash']
    assert '# Личный комментарий вне графа' in source['source_text']
    assert source['entity']['steps']['inspect_model']['attributes']['get'] == 'provenance'
    (args.output / 'result.json').write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n')
    report.update(status='PASS', queue_survived_editor=True, queue_survived_api=True,
                  complete_worker_in_one_check=True, worker_elapsed_s=time.monotonic() - started,
                  control_log=str(args.control_log), steps=len(result['result']['data']['steps']))
    (args.output / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({'status': 'PASS', 'job_id': report['job_id'], 'steps': report['steps'], 'worker_elapsed_s': report['worker_elapsed_s']}))
    jobs.queue.database.close()


if __name__ == '__main__':
    main()
