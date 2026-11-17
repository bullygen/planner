"""Separate worker processes share only immutable inputs and atomic project publications."""

import json
import subprocess
import sys

from fixtures.antenna import demo_intent

from mission_planner.app.job_manager import JobManager
from mission_planner.app.worker import run_worker
from mission_planner.storage.local_project_store import ProjectStore


def workspace(tmp_path):
    store = ProjectStore(tmp_path)
    project = store.create('workers')
    for name, count in [('one', 2), ('two', 3)]:
        intent = demo_intent(scan_count=count)
        intent.name = name
        project.add_item(intent)
    store.save(project.name, project)
    jobs = JobManager(store)
    return store, project, jobs


def test_two_independent_workers_publish_from_one_project_version(tmp_path):
    store, project, jobs = workspace(tmp_path)
    submitted = [jobs.enqueue(project.name, 'schedule', name, {}, 'operator', project.fingerprint())
                 for name in ('one', 'two')]
    processes, streams = [], []
    try:
        for job in submitted:
            claim = jobs.claim(job_id=job['id'])
            stream = (tmp_path / (job['id'] + '.log')).open('w')
            streams.append(stream)
            processes.append(subprocess.Popen([sys.executable, '-m', 'mission_planner.app.run_controller',
                '--data-root', str(store.root), '--job', job['id'], '--token', claim['token']],
                stdout=stream, stderr=subprocess.STDOUT))
        assert [process.wait(timeout=40) for process in processes] == [0, 0]
    finally:
        for process in processes:
            if process.poll() is None:
                process.kill()
                process.wait()
        for stream in streams:
            stream.close()
    current = store.open(project.name)
    for job in submitted:
        final = jobs.get(job['id'])
        assert final['status'] == 'COMPLETE', (final, (tmp_path / (job['id'] + '.log')).read_text())
        assert current.get_item(final['result_name']).status == 'FEASIBLE'
        assert current.get_item(job['id']).project_fingerprint == project.fingerprint()
    assert current.get_item('one').to_dict() == project.get_item('one').to_dict()
    assert current.get_item('two').to_dict() == project.get_item('two').to_dict()


def test_native_process_death_keeps_supervisor_and_next_job_alive(tmp_path, monkeypatch):
    store, project, jobs = workspace(tmp_path)
    first = jobs.enqueue(project.name, 'schedule', 'one', {}, 'operator', project.fingerprint())
    second = jobs.enqueue(project.name, 'schedule', 'two', {}, 'operator', project.fingerprint())
    original = subprocess.Popen

    def crash_driver(command, **options):
        # SIGSEGV in the child models a native driver fault. Disable core dumps;
        # the test certifies process isolation, not any scientific driver model.
        code = ('import os, resource, signal; resource.setrlimit(resource.RLIMIT_CORE, (0, 0)); '
                'os.kill(os.getpid(), signal.SIGSEGV)')
        return original([sys.executable, '-c', code], **options)

    with monkeypatch.context() as patch:
        patch.setattr('mission_planner.app.worker.subprocess.Popen', crash_driver)
        run_worker(store.root, once=True, job_id=first['id'])
    stopped = jobs.get(first['id'])
    assert stopped['status'] == 'PAUSED' and stopped['result_name'] is None
    usage = json.loads((store.project_path(project.name) / 'runs' / first['id'] / 'usage.json').read_text())
    assert usage['exit_code'] == -11
    run_worker(store.root, once=True, job_id=second['id'])
    assert jobs.get(second['id'])['status'] == 'COMPLETE'
    assert jobs.get(first['id'])['status'] == 'PAUSED'
