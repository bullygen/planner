"""HTTP не сохраняет изменённые задания под прежней ссылкой на общий опыт."""

from antenna.system_program_cases import observing_system
from fastapi.testclient import TestClient

from mission_planner.adapters.web.api import create_app
from mission_planner.app.system_programs import compile_system_program
from mission_planner.plugins.experiment.system_bindings import bind_system


def test_http_rejects_modified_compiled_goals_without_changing_project(tmp_path):
    planner, _, system = observing_system()
    program = compile_system_program(planner, bind_system(planner, system))
    planner.project.add_item(program)
    app = create_app(tmp_path, allow_insecure_lan=True, allowed_hosts=["testserver"])
    app.state.store.create(planner.project.name)
    app.state.store.save(planner.project.name, planner.project)
    app.state.auth.create_user("operator", "origin-check-password", "planner", bootstrap=True)
    with TestClient(app) as client:
        login = client.post(
            "/api/session/login", json={"username": "operator", "password": "origin-check-password"}
        )
        client.headers["x-csrf-token"] = login.json()["csrf_token"]
        base = "/api/projects/" + planner.project.name
        version = client.get(base).json()["fingerprint"]
        changed = program.to_dict()
        changed["name"] = "edited-program"
        changed["goals"]["items"]["common-first"]["priority"] += 1.0
        response = client.post(
            base + "/operations/configure", json={"fingerprint": version, "attributes": {"entity": changed}}
        )
        assert response.status_code == 400, response.text
        assert response.json()["code"] == "SYSTEM_GOALS_CHANGED"
        assert client.get(base).json()["fingerprint"] == version
