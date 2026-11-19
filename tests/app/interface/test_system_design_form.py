"""Общий редактор использует объявления полей и модулей, не отдельные формы на алгоритм."""

import json
import subprocess
from pathlib import Path

from tests.app.antenna.system_program_cases import observing_system

from planner.plugins.experiment.design_form import design_schema


def test_parameter_choices_units_variants_and_external_algorithm_schema(tmp_path):
    planner, source, system = observing_system()
    source.provenance["input_form"] = "antenna_model"
    definition = system.to_dict()
    definition["data"]["optimization"] = {
        "variables": [
            {"name": "time", "kind": "parameter", "targets": [{"path": ["observations", 0, "duration_s"]}]}
        ]
    }
    payload = {
        "value": definition,
        "project": planner.project.to_dict(),
        "catalogue": planner.get_catalogue(),
        "rule": design_schema(),
    }
    path = tmp_path / "form.json"
    path.write_text(json.dumps(payload))
    subprocess.run(["node", 'tests/app/interface/system_design_form_ui.js', str(path)], check=True)


def test_optimization_view_selects_exact_saved_point_and_ignores_stale_actions():
    subprocess.run(
        [
            "node",
            'tests/app/interface/system_design_results_ui.js',
            str(Path("src/app/backend/aps_app/legacy_views/outer/optimization/ui/results.js")),
        ],
        check=True,
    )


def test_http_context_validation_reports_an_invalid_parameter_without_creating_a_job(tmp_path):
    from fastapi.testclient import TestClient
    from tests.app.optimization.test_system_design_form import saved_definition

    from aps_app.adapters.web.api import create_app

    planner, _, system = observing_system()
    app = create_app(tmp_path, allow_insecure_lan=True, allowed_hosts=["testserver"])
    app.state.store.create(planner.project.name)
    app.state.store.save(planner.project.name, planner.project)
    app.state.auth.create_user("operator", "design-form-password", "planner", bootstrap=True)
    with TestClient(app) as client:
        login = client.post(
            "/api/session/login", json={"username": "operator", "password": "design-form-password"}
        )
        client.headers["x-csrf-token"] = login.json()["csrf_token"]
        root = "/api/projects/" + planner.project.name
        fingerprint = client.get(root).json()["fingerprint"]
        definition = saved_definition(system)
        definition["data"]["optimization"]["variables"][0]["targets"][0]["path"] = [
            "observations",
            99,
            "duration_s",
        ]
        response = client.post(
            root + "/operations/configure",
            json={"fingerprint": fingerprint, "attributes": {"entity": definition}},
        )
        assert response.status_code == 400 and response.json()["code"] == "SYSTEM_DESIGN_INVALID", (
            response.text
        )
        assert client.get(root).json()["fingerprint"] == fingerprint
        assert client.get("/api/jobs").json() == []
        definition["data"]["optimization"]["variables"][0]["targets"][0]["path"] = [
            "observations",
            0,
            "duration_s",
        ]
        response = client.post(
            root + "/operations/configure",
            json={"fingerprint": fingerprint, "attributes": {"entity": definition}},
        )
        assert response.status_code == 200, response.text
