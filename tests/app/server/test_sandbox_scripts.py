"""Submit real project code to the installed worker in a single APS container."""

import sys
import time
from concurrent.futures import ThreadPoolExecutor
from importlib import metadata
from pathlib import Path

import pytest

import aps_app
from aps_app.jobs.job_manager import JobManager
from aps_app.jobs.queue.store import SQLQueueStore
from aps_app.jobs.worker import supervise_job
from aps_app.projects.service import ProjectService
from aps_app.workspaces.service import Workspaces
from planner.errors import PlannerError
from planner.storage.local_project_store import ProjectStore


@pytest.fixture
def workspace(database, tmp_path, monkeypatch):
    monkeypatch.setenv('APS_SCRIPT_EXECUTOR', 'sandbox')
    monkeypatch.setenv('COORDINATOR_PRIVATE_SECRET', 'not-for-user-programs')
    store = ProjectStore(tmp_path / 'data')
    jobs = JobManager(store, queue_store=SQLQueueStore(database))
    projects = ProjectService(database, store, jobs=jobs)
    created = projects.create('owner')
    project = created['project_id']
    projects.fork(project, created['revision'], 'work', 'owner')
    service = Workspaces(projects)
    ws = service.create(project, 'work', 'owner', revision=created['revision'], graph_name='')

    def submit(name, code, **results):
        row = service.read(project, 'owner', ws['id'])
        saved = service.save(project, 'owner', ws['id'], version=row['version'],
            changes={'analysis.py': code}, request_key='save-' + name)
        config = dict(files=['analysis.py'], entrypoint='analysis.py', inputs={}, results=results, outputs={
            'report': dict(path='report.json', media_type='application/json', max_bytes=1024**2, json_schema=True)},
            network='none', disk_bytes=8 * 1024**2, log_bytes=8192, seed=7, argv=[], environment={})
        accepted = service.apply_script(project, 'owner', ws['id'], version=saved['version'],
            base_revision=row['base_revision'], name=name, configuration=config, request_key='apply-' + name)
        assert accepted['status'] == 'accepted', accepted
        args = dict(version=accepted['workspace_version'], script_request=accepted['script_request'],
                    budget=None, environment=None, request_key='submit-' + name)
        queued = service.submit_script(project, 'owner', ws['id'], **args)
        assert service.submit_script(project, 'owner', ws['id'], **args) == queued
        return queued['job_id']

    return service, project, ws['id'], submit


def test_sandbox_is_opt_in_for_process_workers(workspace, monkeypatch):
    service, _, _, submit = workspace
    jobs = service.projects.jobs
    job = submit('trial', 'print(42)')
    assert jobs.read_request(jobs.get(job))['execution_requirements']['executor'] == 'sandbox'
    monkeypatch.delenv('APS_SCRIPT_EXECUTOR')
    assert jobs.claim(job_id=job) is None
    monkeypatch.setenv('APS_SCRIPT_EXECUTOR', 'sandbox')
    budget = jobs.get(job)['attributes']['compute_budget']
    jobs.queue.resources.configure_pool('local', capacity={
        'cpu_count': budget['cpu_count'], 'rss_bytes': budget['rss_bytes'], 'max_jobs': 1})
    claim = jobs.claim(job_id=job)
    assert claim
    jobs.request(job, 'cancel')
    supervise_job(jobs.store, jobs, claim)
    assert jobs.get(job)['status'] == 'CANCELLED'
    assert jobs.queue.resources.snapshot()['pools'][0]['reserved']['max_jobs'] == 0


def test_sandbox_initialization_error_does_not_run_program(tmp_path, monkeypatch):
    from aps_app.scripts import child, sandbox

    def unavailable(*args):
        raise OSError('kernel restriction missing')

    context = tmp_path / 'context.json'
    context.write_text('{}')
    monkeypatch.setattr(sys, 'argv', ['child', '--context', str(context), '--sandbox-parent', '1', '--disk-bytes', '1024'])
    monkeypatch.setattr(sandbox, 'confine', unavailable)
    monkeypatch.setattr(child.runpy, 'run_path', lambda *_args, **_kwargs: pytest.fail('unconfined program'))
    with pytest.raises(SystemExit) as caught:
        child.main()
    assert caught.value.code == 126


def run(jobs, job):
    claim = jobs.claim(job_id=job)
    if Path(aps_app.__file__).resolve() != Path(metadata.distribution('aps-app').locate_file('aps_app/__init__.py')).resolve():
        with pytest.raises(PlannerError, match='ENVIRONMENT_NOT_INSTALLED'):
            supervise_job(jobs.store, jobs, claim)
        return False
    supervise_job(jobs.store, jobs, claim)
    return True


def report(service, project, ws, job):
    jobs = service.projects.jobs
    directory = jobs.store.project_path(project) / 'runs' / job
    assert jobs.get(job)['status'] == 'COMPLETE', (jobs.get(job)['error'], (directory / 'worker.log').read_text())
    return service.job(project, 'owner', ws, job, result=True)['analysis_report']


def test_sandbox_antenna_study(workspace):
    service, project, ws, submit = workspace
    job = submit('study', Path('tutorials/optimization/09_antenna_study.py').read_text())
    if run(service.projects.jobs, job):
        data = report(service, project, ws, job)
        assert data['trials'][data['best']]['noise_jy'] == pytest.approx(.2)


def test_sandbox_cancel_running_program(workspace):
    service, project, _, submit = workspace
    jobs = service.projects.jobs
    job = submit('waiting', '''import os, time
from pathlib import Path
Path('ready').write_text(str(os.getpid()))
time.sleep(15)
''')
    marker = jobs.store.project_path(project) / 'runs' / job / 'attempts/1/work/run/script/outputs/ready'
    with ThreadPoolExecutor(max_workers=1) as pool:
        running = pool.submit(run, jobs, job)
        while not running.done():
            if marker.exists() and marker.stat().st_size:
                jobs.request(job, 'cancel')
                break
            time.sleep(.05)
        if not running.result():
            return
    assert jobs.get(job)['status'] == 'CANCELLED'
    assert jobs.get(job)['executor_stopped_at'] is not None
    assert not (Path('/proc') / marker.read_text()).exists()


def test_sandbox_eda_reuses_result_and_blocks_undeclared_data(workspace, tmp_path):
    service, project, ws, submit = workspace
    jobs = service.projects.jobs
    first = submit('sample', 'from planner.client.script import output_path\noutput_path("report").write_text("21")\n')
    if not run(jobs, first):
        return
    assert report(service, project, ws, first) == 21
    path, media = service.script_output(project, 'owner', ws, first, 'report')
    assert media == 'application/json' and path.read_bytes() == b'21'
    with pytest.raises(PlannerError):
        service.script_output(project, 'owner', ws, first, 'log/stdout')
    with pytest.raises(PlannerError):
        service.script_output(project, 'other', ws, first, 'report')
    selected = service.script_inputs(project, 'owner', ws)['runs'][0]
    assert selected['job_id'] == first
    with pytest.raises(PlannerError):
        service.script_inputs(project, 'other', ws)
    with pytest.raises(PlannerError):
        service.job(project, 'other', ws, first, result=True)
    secret = tmp_path / 'foreign.txt'
    secret.write_text('private')
    second = submit('double', f'''import os, socket
from pathlib import Path
from planner.client.script import input_path, output_path, read_result
import numpy as np
from astropy import units as u
from matplotlib.figure import Figure
assert 'COORDINATOR_PRIVATE_SECRET' not in os.environ
secret = Path({str(secret)!r})
for action in [secret.read_bytes, lambda: secret.write_text('changed'), lambda: secret.parent.iterdir().__next__(),
               lambda: input_path('sample').write_text('changed'), socket.socket, os.fork,
               lambda: os.kill(os.getppid(), 0), lambda: Path('/proc/self/environ').read_bytes()]:
    try:
        action()
    except PermissionError:
        continue
    raise AssertionError(action)
Figure().savefig('figure.png')
output_path('report').write_text(str(int(np.sum([read_result('sample')] * 2) * u.s / u.s)))
''', sample=dict(job_id=first, revision=selected['revision'], step='report', variant=None))
    run(jobs, second)
    assert secret.read_text() == 'private'
    assert report(service, project, ws, second) == 42


def test_sandbox_disk_limit_after_closing_output_streams(workspace):
    service, _, _, submit = workspace
    jobs = service.projects.jobs
    job = submit('large', '''import os, time
from pathlib import Path
os.close(1)
os.close(2)
time.sleep(.4)
for name in ('one', 'two'):
    with Path(name).open('wb') as stream:
        stream.truncate(5 * 1024**2)
Path('report.json').write_text('0')
''')
    if not run(jobs, job):
        return
    final = jobs.get(job)
    assert final['status'] == 'FAILED' and 'JOB_DISK_LIMIT' in final['error']
    assert final['executor_stopped_at'] is not None


def test_sandbox_waits_for_font_timer_but_refuses_a_remaining_thread(monkeypatch):
    from aps_app.scripts import sandbox

    snapshots = iter([['1', '2'], ['1']])
    monkeypatch.setattr(sandbox.os, 'listdir', lambda path: next(snapshots))
    sandbox.wait_for_single_thread()
    monkeypatch.setattr(sandbox.os, 'listdir', lambda path: ['1', '2'])
    with pytest.raises(RuntimeError, match='один поток'):
        sandbox.wait_for_single_thread()
