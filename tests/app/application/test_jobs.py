"""Job snapshots, process isolation и сохранение правок проекта во время расчёта."""

import json
import pytest

from aps_app.jobs.job_manager import JobManager
from aps_app.jobs.worker import run_worker
from tests.fixtures.antenna import demo_intent
from planner.storage.local_project_store import ProjectStore


@pytest.mark.parametrize("transfer", ["import", "clone"])
def test_first_job_in_transferred_project_without_previous_runs(tmp_path, transfer):
    """Пустые runtime каталоги не попадают в bundle, но первый job должен запускаться."""
    store = ProjectStore(tmp_path / "data")
    source = store.create("source")
    source.add_item(demo_intent(scan_count=4))
    store.save("source", source)
    assert not list((store.project_path("source") / "runs").iterdir())
    if transfer == "clone":
        copied = store.clone("source", "copy")
    else:
        archive = store.export_bundle("source", tmp_path / "source.tar.gz")
        copied = store.import_bundle("copy", archive)
    manager = JobManager(store)
    job = manager.enqueue("copy", "schedule", "antenna-demo", {}, "operator", copied.fingerprint())
    run_worker(tmp_path / "data", once=True, job_id=job["id"])
    result = manager.get(job["id"])
    assert result["status"] == "COMPLETE", result
    assert store.open("copy").get_item(result["result_name"]).status == "FEASIBLE"


def test_job_process_uses_snapshot_and_merges_only_results(tmp_path):
    """Редактирование после enqueue сохраняется; child выполняет исходную конфигурацию."""
    store = ProjectStore(tmp_path)
    project = store.create("jobs")
    project.add_item(demo_intent(scan_count=4))
    store.save("jobs", project)
    manager = JobManager(store)
    job = manager.enqueue("jobs", "evaluate", "antenna-demo", {}, "operator", project.fingerprint())
    def edit(current):
        """Пользовательская правка во время queued job."""
        current.get_item("metadata").title = "Новая рабочая версия"
        current.get_item("antenna-demo").snapshot.config["stations"][0]["available"] = False
    store.mutate("jobs", edit)
    run_worker(tmp_path, once=True)
    finished = manager.get(job["id"])
    assert finished["status"] == "COMPLETE", finished
    reopened = store.open("jobs")
    assert reopened.get_item("metadata").title == "Новая рабочая версия"
    assert not reopened.get_item("antenna-demo").snapshot.config["stations"][0]["available"]
    assert reopened.get_item(finished["result_name"]).feasible
    manifest = json.loads((store.project_path("jobs") / "runs" / job["id"] / "manifest.json").read_text())
    assert manifest["state"] == "COMPLETE" and manifest["journal_sha256"]
    assert reopened.get_item(job["id"]).journal_sha256 == manifest["journal_sha256"]


def test_queued_pause_resume_cancel_survive_reopen(tmp_path):
    """Статусы не живут только в памяти HTTP процесса."""
    store = ProjectStore(tmp_path)
    project = store.create("jobs")
    project.add_item(demo_intent(scan_count=4))
    store.save("jobs", project)
    manager = JobManager(store)
    job = manager.enqueue("jobs", "evaluate", "antenna-demo", {}, "operator", project.fingerprint())
    assert manager.request(job["id"], "pause")["status"] == "PAUSED"
    assert JobManager(store).request(job["id"], "resume")["status"] == "QUEUED"
    assert JobManager(store).request(job["id"], "cancel")["status"] == "CANCELLED"


def test_specific_claim_preserves_earlier_unrelated_job(tmp_path):
    """Python сценарий/CLI --wait не исполняет чужие более ранние задания."""
    store = ProjectStore(tmp_path)
    project = store.create("claims")
    project.add_item(demo_intent(scan_count=2))
    store.save("claims", project)
    jobs = JobManager(store)
    first = jobs.enqueue("claims", "evaluate", "antenna-demo", {}, "first", project.fingerprint())
    second = jobs.enqueue("claims", "evaluate", "antenna-demo", {}, "second", project.fingerprint())
    assert jobs.claim(job_id=second["id"])["id"] == second["id"]
    assert jobs.get(first["id"])["status"] == "QUEUED"
    assert jobs.claim(job_id=second["id"]) is None


def test_finished_run_replay_preserves_source_project(tmp_path):
    """MSB journal повторяется с immutable input; replay не меняет исходный проект."""
    from planner.runtime.runs.replay import replay_run
    store = ProjectStore(tmp_path)
    project = store.create("original")
    project.add_item(demo_intent(scan_count=4))
    store.save("original", project)
    jobs = JobManager(store)
    job = jobs.enqueue("original", "evaluate", "antenna-demo", {}, "local-test", project.fingerprint())
    run_worker(tmp_path, once=True)
    assert jobs.get(job["id"])["status"] == "COMPLETE", jobs.get(job["id"])
    source_hash = store.open("original").fingerprint()
    report = replay_run(store, "original", job["id"], "reproduced")
    assert not report["versions_changed"] and not report["failed_steps"], report
    assert report["same_output"], report
    journal = json.loads((store.project_path("original") / "runs" / job["id"] / "journal.json").read_bytes())
    assert report["verified_nested_dispatches"] == len(journal) > 1
    assert store.open("original").fingerprint() == source_hash


def test_supervisor_enforces_budget_and_persists_usage(tmp_path, monkeypatch):
    """Короткий wall budget срабатывает снаружи интерпретатора/блокирующих extensions."""
    store = ProjectStore(tmp_path)
    project = store.create("limited")
    project.add_item(demo_intent(scan_count=4))
    store.save("limited", project)
    jobs = JobManager(store)
    job = jobs.enqueue("limited", "evaluate", "antenna-demo", {"compute_budget": {"wall_time_s": .5}}, "test", project.fingerprint())
    import subprocess
    import sys
    original = subprocess.Popen
    started = []
    def blocking_driver(command, **options):
        # A real child deliberately ignores cooperative budget callbacks. The
        # separate staging-budget tests cover expiry before this child exists.
        process = original([sys.executable, '-c', 'import time; time.sleep(30)'], **options)
        started.append(process)
        return process
    with monkeypatch.context() as patch:
        patch.setattr('aps_app.jobs.worker.subprocess.Popen', blocking_driver)
        run_worker(tmp_path, once=True)
    final = jobs.get(job["id"])
    assert final["status"] == "FAILED" and "0212_COMPUTE_BUDGET_EXHAUSTED" in final["error"]
    usage = json.loads((store.project_path("limited") / "runs" / job["id"] / "usage.json").read_text())
    assert started and all(process.poll() is not None for process in started)
    assert usage["wall_time_s"] >= .5 and usage["forced_stop"]
    assert usage["limits"]["wall_time_s"] == .5
    assert final["result_name"] is None


def test_native_call_budget_survives_resume(tmp_path):
    from aps_app.jobs.compute_budget import RuntimeBudget, resolve_limits
    from planner.errors import PlannerError
    budget = RuntimeBudget(tmp_path, resolve_limits({"simulator_calls": 1}))
    budget.consume_simulator_call()
    resumed = RuntimeBudget(tmp_path, resolve_limits({"simulator_calls": 1}))
    with pytest.raises(PlannerError, match="COMPUTE_BUDGET_EXHAUSTED"):
        resumed.consume_simulator_call()
    with pytest.raises(PlannerError, match="COMPUTE_BUDGET_INVALID"):
        resolve_limits({"cpu_time_s": float("nan")})


def test_cancel_grace_bounds_uncooperative_child(tmp_path):
    import threading
    import time
    store = ProjectStore(tmp_path)
    project = store.create("cancel-job")
    project.add_item(demo_intent(scan_count=4))
    store.save("cancel-job", project)
    jobs = JobManager(store)
    job = jobs.enqueue("cancel-job", "evaluate", "antenna-demo", {"compute_budget": {"cancel_grace_s": .01}}, "test", project.fingerprint())
    errors = []
    def cancel():
        try:
            deadline = time.monotonic() + 5.
            while jobs.get(job["id"])["pid"] is None and time.monotonic() < deadline:
                time.sleep(.01)
            jobs.request(job["id"], "cancel")
        except Exception as error:
            errors.append(error)
    thread = threading.Thread(target=cancel)
    thread.start()
    run_worker(tmp_path, once=True)
    thread.join()
    assert not errors
    assert jobs.get(job["id"])["status"] == "CANCELLED"


def test_monitor_stops_native_session_but_preserves_unrelated_process(tmp_path):
    """setsid ребёнок SOAP остаётся собственным процессом job, а чужой sleep сохраняется."""
    import os
    import subprocess
    import sys
    import time
    import uuid
    import psutil
    from aps_app.jobs.compute_budget import ProcessMonitor, resolve_limits
    marker = uuid.uuid4().hex
    script = "import subprocess,sys,time; p=subprocess.Popen([sys.executable,'-c','import time; time.sleep(30)'],start_new_session=True); print(p.pid,flush=True); time.sleep(30)"
    other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    process = subprocess.Popen([sys.executable, "-c", script], stdout=subprocess.PIPE, text=True,
                               env=dict(os.environ, MISSION_PLANNER_JOB_MARKER=marker), start_new_session=True)
    try:
        child = psutil.Process(int(process.stdout.readline()))
        monitor = ProcessMonitor(process, marker, tmp_path, resolve_limits())
        assert monitor.sample()["rss_bytes"] > 0
        monitor.terminate(grace_s=.1)
        process.wait(timeout=3)
        time.sleep(.05)
        assert not child.is_running() or child.status() == psutil.STATUS_ZOMBIE
        assert other.poll() is None
    finally:
        if process.poll() is None:
            process.kill()
        process.wait()
        other.terminate()
        other.wait()


def test_unexpected_error_is_numbered_in_queue_and_trace(tmp_path, monkeypatch):
    from aps_app.jobs import run_controller

    store = ProjectStore(tmp_path)
    project = store.create('test-error')
    project.add_item(demo_intent(scan_count=2))
    store.save(project.name, project)
    jobs = JobManager(store)
    job = jobs.enqueue(project.name, 'evaluate', 'antenna-demo', {}, 'test', project.fingerprint())
    attempt = jobs.claim(job_id=job['id'])

    def failed(*args):
        raise RuntimeError('private-value')

    monkeypatch.setattr(run_controller, 'invoke_request', failed)
    run_controller.execute_job(tmp_path, job['id'], attempt['token'])
    final = jobs.get(job['id'])
    assert final['status'] == 'FAILED'
    failure = json.loads((store.project_path(project.name) / 'runs' / job['id'] / 'error.json').read_bytes())
    assert failure['code'] and failure['code'][5:] == 'JOB_EXECUTION_FAILED'
    assert final['error'] == failure['error'] and final['error'].startswith(failure['code'] + ': ')
    assert 'private-value' not in final['error'] and 'private-value' in failure['traceback']


@pytest.mark.parametrize('args,symbol', [(['bootstrap-admin', '--password-file', 'absent'], 'FILE_NOT_FOUND'),
    (['run', 'project', 'evaluate', 'intent', '--attributes', 'broken.json'], 'JSON_INVALID'),
    (['invalid'], 'CLI_ARGUMENT_INVALID')])
def test_cli_reports_rejections_without_a_traceback(tmp_path, monkeypatch, capsys, args, symbol):
    from aps_app.adapters.cli import main
    monkeypatch.chdir(tmp_path)
    (tmp_path / 'broken.json').write_text('{')
    monkeypatch.setenv('MISSION_PLANNER_DATA', str(tmp_path))
    with pytest.raises(SystemExit) as failure:
        main(args)
    assert failure.value.code == 2 and '_' + symbol + ': ' in capsys.readouterr().err
