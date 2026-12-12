"""Real lease renewal during delayed I/O, cancellation, fencing and spent time."""

import json
import threading
import time

import pytest
from aps_app.jobs.offline import bundle
from aps_app.jobs.queue.claim_keeper import ClaimKeeper
from aps_app.jobs.execution.invocation import JobInterrupted
from aps_app.jobs.job_manager import JobManager
from aps_app.jobs.queue.store import SQLQueueStore
from aps_app.jobs.worker import supervise_job

from planner.domain import DataProduct, EngineProfile, PipelineDefinition
from planner.errors import PlannerError
from planner.storage.local_project_store import ProjectStore


@pytest.fixture
def make_attempt(database, tmp_path):
    store = ProjectStore(tmp_path / 'data')
    project = store.create('staging')
    reference = store.put_artifact(project.name, b'x' * (2 * 1024**2), media_type='application/octet-stream')
    project.add_item(DataProduct(name='input', format_id='fixture', data={'value': 7}, artifacts={'data': reference}))
    project.add_item(PipelineDefinition(name='graph', profile=EngineProfile(name='explicit'),
        steps={'read': {'operation': 'inspect', 'obj': '@input', 'get': 'data'}}))
    store.save(project.name, project)
    manager = JobManager(store, queue_store=SQLQueueStore(database, lease_seconds=1.))
    manager.queue.resources.configure_pool('local', capacity={'cpu_count': 1, 'rss_bytes': 512 * 1024**2, 'max_jobs': 1})
    def create(*, wall=10.):
        job = manager.enqueue(project.name, 'run_pipeline', 'graph', {'bindings': {'input': 'input'},
            'compute_budget': {'cpu_count': 1, 'rss_bytes': 256 * 1024**2, 'wall_time_s': wall}},
            'operator', project.fingerprint())
        claim = manager.claim(job_id=job['id'])
        directory = store.project_path(project.name) / 'runs' / job['id']
        return store, manager, claim, directory, reference
    return create


def test_staging_outlasts_lease_without_changing_generation_or_state_version(make_attempt, tmp_path):
    store, jobs, claim, directory, _ = make_attempt()
    slept = False
    with ClaimKeeper(jobs, claim, directory) as keeper:
        def delayed():
            nonlocal slept
            if not slept:
                slept = True
                time.sleep(1.2)  # Model an I/O wait longer than this fixture's real SQL lease.
            keeper.check()
        destination = bundle.prepare_bundle(store, jobs, claim, tmp_path / 'input', control=delayed)
        current = jobs.get(claim['id'])
        assert current['lease_expires_at'] > claim['lease_expires_at']
        assert current['fencing_token'] == claim['fencing_token'] and current['version'] == claim['version']
        bundle.verify_bundle(destination)
    assert not keeper.thread.is_alive()
    usage = json.loads((directory / 'usage.json').read_text())
    assert usage['preparation_wall_time_s'] >= 1.2 and usage['wall_time_s'] == usage['preparation_wall_time_s']


@pytest.mark.parametrize('action, expected', [('pause', 'PAUSED'), ('cancel', 'CANCELLED')])
def test_supervisor_control_during_input_hashing_starts_no_process(make_attempt, monkeypatch, action, expected):
    store, jobs, claim, directory, reference = make_attempt()
    entered, requested = threading.Event(), threading.Event()
    failures = []
    def request():
        try:
            assert entered.wait(3)
            jobs.request(claim['id'], action)
        except BaseException as error:
            failures.append(error)
        finally:
            requested.set()
    actor = threading.Thread(target=request)
    original = bundle.checked_digest
    def wait_for_control(path, control=None):
        if path.name == reference.sha256 and control is not None:
            entered.set()
            assert requested.wait(3)
            until = time.monotonic() + 2.
            while time.monotonic() < until:
                control()
                time.sleep(.02)
            pytest.fail('The staging callback did not observe the requested control')
        return original(path, control)
    monkeypatch.setattr(bundle, 'checked_digest', wait_for_control)
    monkeypatch.setattr('aps_app.jobs.worker.subprocess.Popen', lambda *_args, **_kwargs: pytest.fail('Popen during cancelled preparation'))
    actor.start()
    try:
        supervise_job(store, jobs, claim)
    finally:
        actor.join(timeout=3)
    assert not actor.is_alive() and not failures
    final = jobs.get(claim['id'])
    assert final['status'] == expected and final['executor_stopped_at'] is not None
    assert jobs.queue.resources.snapshot()['pools'][0]['reserved']['max_jobs'] == 0
    assert not (directory / 'journal.json').exists()
    assert json.loads((directory / 'usage.json').read_text())['wall_time_s'] > 0


def test_partial_bundle_is_removed_on_control_interruption(make_attempt, tmp_path):
    store, jobs, claim, _, reference = make_attempt()
    target = tmp_path / 'bundle'
    observed_bytes = []
    def stop_after_copy_started():
        for temporary in tmp_path.glob('.job-input-*'):
            copied = temporary / 'artifacts' / reference.relative_path
            if copied.exists() and copied.stat().st_size:
                observed_bytes.append(copied.stat().st_size)
                raise JobInterrupted('CANCELLED')
    with pytest.raises(JobInterrupted):
        bundle.prepare_bundle(store, jobs, claim, target, control=stop_after_copy_started)
    assert observed_bytes and not target.exists() and not list(tmp_path.glob('.job-input-*'))
    assert len(store.read_artifact(claim['project_id'], reference)) == reference.size_bytes


def test_late_keeper_cannot_change_new_attempt(make_attempt):
    _, jobs, first, directory, _ = make_attempt()
    second = None
    with pytest.raises(PlannerError, match='JOB_CLAIM_LOST'):
        with ClaimKeeper(jobs, first, directory) as keeper:
            jobs.queue.recover_stopped(first['id'], first['token'], first['fencing_token'], executor_stopped=True)
            jobs.request(first['id'], 'resume')
            second = jobs.claim(job_id=first['id'])
            until = time.monotonic() + .8
            while time.monotonic() < until:
                keeper.check()
                time.sleep(.02)
            pytest.fail('Stale keeper remained valid')
    assert second is not None and jobs.get(first['id'])['token'] == second['token']
    assert not (directory / 'usage.json').exists()


def test_preparation_spends_wall_budget_and_resume_does_not_reset_it(make_attempt):
    _, jobs, first, directory, _ = make_attempt(wall=.2)
    with pytest.raises(PlannerError, match='COMPUTE_BUDGET_EXHAUSTED'):
        with ClaimKeeper(jobs, first, directory) as keeper:
            time.sleep(.25)
            keeper.check()
    usage = json.loads((directory / 'usage.json').read_text())
    assert usage['wall_time_s'] >= .25
    jobs.queue.recover_stopped(first['id'], first['token'], first['fencing_token'], executor_stopped=True)
    jobs.request(first['id'], 'resume')
    second = jobs.claim(job_id=first['id'])
    with pytest.raises(PlannerError, match='COMPUTE_BUDGET_EXHAUSTED'):
        with ClaimKeeper(jobs, second, directory) as keeper:
            keeper.check()
