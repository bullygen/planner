"""Версии кэша на малых файлах и искусственном evaluator, без физических прогонов."""

import json

from planner.runtime import provenance
from planner import MissionPlanner
from tests.fixtures.antenna import demo_intent

from planner.storage.local_project_store import ProjectStore, atomic_json
from tests.fixtures.native_models import isolated_soap as isolated_soap


def test_resume_rejects_changed_assets_before_operation(tmp_path, isolated_soap):
    from aps_app.jobs.job_manager import JobManager
    from aps_app.jobs.run_controller import execute_job
    store = ProjectStore(tmp_path / "data")
    project = store.create("source")
    intent = demo_intent(scan_count=1)
    project.add_item(intent)
    store.save("source", project)
    jobs = JobManager(store)
    job = jobs.enqueue("source", "evaluate", intent.name, {}, "fixture", project.fingerprint())
    claim = jobs.claim(job_id=job["id"])
    directory = store.project_path("source") / "runs" / job["id"]
    atomic_json(directory / "manifest.json", {
        "versions": provenance.software_manifest(planner=MissionPlanner(project, artifact_store=store))})
    (isolated_soap / "data/Files/ephemeris.txt").write_text("fixture-v2")
    execute_job(store.root, job["id"], claim["token"])
    result = jobs.get(job["id"])
    assert result["status"] == "FAILED" and "Версии изменились" in result["error"]
    assert json.loads((directory / "manifest.json").read_text())["state"] == "FAILED"
    assert json.loads((directory / "error.json").read_text())["code"] == "1623_VERSION_MISMATCH"
    assert not (directory / "journal.json").exists()
