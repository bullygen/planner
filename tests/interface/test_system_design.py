"""HTTP/worker публикует варианты как данные проекта, доступные следующему worker."""

from antenna.system_program_cases import observing_system
from fastapi.testclient import TestClient

from mission_planner.adapters.web.api import create_app
from mission_planner.app.job_manager import JobManager
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.app.worker import run_worker
from mission_planner.plugins.experiment.system_search_tasks import design_candidate


def test_http_search_and_selection_survive_new_worker_and_run_directory(tmp_path):
    planner, physical, system = observing_system()
    before = physical.to_dict()
    app = create_app(tmp_path, allow_insecure_lan=True, allowed_hosts=["testserver"])
    store = app.state.store
    store.create(planner.project.name)
    store.save(planner.project.name, planner.project)
    app.state.auth.create_user("operator", "system-design-password", "planner", bootstrap=True)
    budget = {
        "cpu_count": 1,
        "rss_bytes": 512 * 1024**2,
        "wall_time_s": 40.0,
        "cpu_time_s": 40.0,
        "simulator_calls": 40,
        "cancel_grace_s": 1.0,
    }
    with TestClient(app) as client:
        login = client.post(
            "/api/session/login", json={"username": "operator", "password": "system-design-password"}
        )
        client.headers["x-csrf-token"] = login.json()["csrf_token"]
        root = "/api/projects/" + planner.project.name

        def run(name, attributes):
            response = client.post(
                root + "/operations/run_task",
                json={
                    "fingerprint": client.get(root).json()["fingerprint"],
                    "object_name": name,
                    "attributes": {**attributes, "compute_budget": budget},
                },
            )
            assert response.status_code == 200, response.text
            job_id = response.json()["job"]["id"]
            run_worker(tmp_path, once=True, job_id=job_id)
            job = JobManager(store).get(job_id)
            assert job["status"] == "COMPLETE", job.get("error")
            return store.open(planner.project.name).get_item(job["result_name"])

        result = run(
            system.name,
            {
                "task": "optimize_experiment_system",
                "variables": [
                    {
                        "name": "exposure_s",
                        "bounds": [20.0, 25.0],
                        "step": 5.0,
                        "targets": [{"path": ["observations", 0, "duration_s"]}],
                    }
                ],
                "parameters": {"generations": 1, "population": 4},
                "repair_limit": 0,
            },
        )
        assert result.artifacts and result.results["front"]
        # Ни исходный каталог задания, ни экземпляр evaluator не нужны читателю.
        reopened = MissionPlanner(store.open(planner.project.name), artifact_store=store)
        saved = design_candidate(reopened, result)
        assert saved["evaluation"]["feasible"] and saved["project"]
        selected = run(result.name, {"task": "select_experiment_design", "index": 0})
        final = run(selected.name, {"task": "evaluate_experiment_system", "repair_limit": 0})
        assert final.feasible and final.objectives == saved["evaluation"]["objectives"]
        project = store.open(planner.project.name)
        assert project.get_item(physical.name).to_dict() == before
        assert project.get_item(system.name).to_dict() == system.to_dict()
