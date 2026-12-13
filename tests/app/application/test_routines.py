"""Применение процедур: метаданные, малые domains GDS и подменённый L3; без миссий."""

from tests.fixtures.procedures import routine_input as fixture


def test_routine_instantiation_is_queued_under_worker_budget(tmp_path):
    from fastapi.testclient import TestClient
    from aps_app.adapters.web.api import create_app
    from planner.storage.local_project_store import ProjectStore
    from aps_app.jobs.worker import run_worker
    app = create_app(tmp_path, allow_insecure_lan=True, allowed_hosts=["testserver"])
    app.state.auth.create_user("operator", "routine-test-password", "admin", bootstrap=True)
    store = ProjectStore(tmp_path)
    project = store.create("routines")
    intent, definition, _ = fixture()
    project.add_item(intent); project.add_item(definition); store.save(project.name, project)
    with TestClient(app) as client:
        response = client.post("/api/session/login", json={"username": "operator", "password": "routine-test-password"})
        client.headers["x-csrf-token"] = response.json()["csrf_token"]
        response = client.post("/api/projects/routines/operations/instantiate_routine", json={
            "object_name": intent.name, "fingerprint": project.fingerprint(), "attributes": {
                "routine_name": definition.name, "goal_name": "created", "target_id": "target",
                "parameters": {"duration_s": 2.}, "windows": [{"name": "w", "start_s": 0., "end_s": 10.}]}})
        assert response.status_code == 200, response.text
        job = response.json()["job"]
        assert job["status"] == "QUEUED"
        run_worker(tmp_path, once=True, job_id=job["id"])
        status = next(row for row in client.get("/api/jobs").json() if row["id"] == job["id"])
        assert status["status"] == "COMPLETE", status
    assert not store.open("routines").get_item(intent.name).goals.get_items()
