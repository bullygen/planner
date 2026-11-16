"""HTTP/RBAC/CSRF границы проверяются реальными sessions и project storage."""

import json
import tarfile
from io import BytesIO

import pytest
from fastapi.testclient import TestClient

from mission_planner.adapters.web.api import create_app
from mission_planner.app.worker import run_worker
from mission_planner.errors import PlannerError
from mission_planner.security.auth import AuthStore


@pytest.fixture
def server(tmp_path):
    """Никаких известных паролей по умолчанию в server runtime."""
    app = create_app(tmp_path, allow_insecure_lan=True, allowed_hosts=["testserver"])
    app.state.auth.create_user("operator", "test-password-with-length", "admin", bootstrap=True)
    with TestClient(app) as client:
        yield app, client


def login(client, username="operator", password="test-password-with-length"):
    """Клиент хранит HttpOnly cookie, CSRF приходит отдельным значением."""
    response = client.post("/api/session/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text
    client.headers["x-csrf-token"] = response.json()["csrf_token"]
    return response


def test_reference_requires_session_and_preserves_csp(tmp_path, monkeypatch):
    """Справочник из доверенного image root не открывает соседние файлы и inline JS."""
    docs = tmp_path / "reference"
    docs.mkdir()
    (docs / "index.html").write_text('<html lang="ru"><body>Справочник</body></html>')
    (docs / "style.css").write_text("body { color: black; }")
    (docs / "private.json").write_text('{}')
    monkeypatch.setenv("MISSION_PLANNER_DOCS_ROOT", str(docs))
    app = create_app(tmp_path / "data", allow_insecure_lan=True, allowed_hosts=["testserver"])
    app.state.auth.create_user("operator", "test-password-with-length", "admin", bootstrap=True)
    with TestClient(app) as client:
        assert client.get("/reference/index.html").status_code == 401
        login(client)
        catalogue = client.get("/api/catalogue").json()
        assert catalogue["reference_url"] == "/reference/index.html"
        assert catalogue["configuration_help"]["schema_version"] == "configuration-help-1.0"
        assert client.get("/static/configuration_help.js").status_code == 200
        assert client.get("/static/preferences.js").status_code == 200
        response = client.get("/reference/index.html")
        assert response.status_code == 200 and "Справочник" in response.text
        assert "unsafe-inline" not in response.headers["content-security-policy"]
        assert client.get("/reference/style.css").status_code == 200
        assert client.get("/reference/private.json").status_code == 400
        assert client.get("/reference/%2e%2e%2foutside.html").status_code == 400


def test_configuration_versions_keep_original_and_publish_supported_types(server):
    """JSON editor создаёт отдельную версию; результат вычисления нельзя подделать configure."""
    _app, client = server
    login(client)
    catalogue = client.get("/api/catalogue").json()
    assert "ScenarioGeneratorConfig" in catalogue["configuration_types"]
    assert "TwinRunResult" not in catalogue["configuration_types"]
    assert client.get("/static/configuration_editor.js").status_code == 200
    assert client.post("/api/projects", json={"id": "configuration-versions"}).status_code == 200
    url = "/api/projects/configuration-versions"
    fingerprint = client.get(url).json()["fingerprint"]
    original = {"type": "ScenarioGeneratorConfig", "name": "original", "config": {"teacher": {"restarts": 2}}}
    response = client.post(url + "/operations/configure", json={"fingerprint": fingerprint, "attributes": {"entity": original}})
    assert response.status_code == 200, response.text
    fingerprint = response.json()["fingerprint"]
    changed = {**original, "name": "changed", "config": {"teacher": {"restarts": 3}}}
    response = client.post(url + "/operations/configure", json={"fingerprint": fingerprint, "attributes": {"entity": changed}})
    assert response.status_code == 200, response.text
    state = client.get(url).json()
    assert state["project"]["items"]["original"]["config"]["teacher"]["restarts"] == 2
    assert state["project"]["items"]["changed"]["config"]["teacher"]["restarts"] == 3
    response = client.post(url + "/operations/configure", json={"fingerprint": state["fingerprint"],
        "attributes": {"entity": {"type": "TwinRunResult", "name": "forged"}}})
    assert response.status_code == 400 and response.json()["code"] == "CONFIG_TYPE_FORBIDDEN"
    response = client.post(url + "/operations/configure", json={"fingerprint": fingerprint,
        "attributes": {"entity": {**changed, "name": "stale"}}})
    assert response.status_code == 409 and response.json()["code"] == "REVISION_CONFLICT"
    for attributes in ([], None, {"entity": changed, "raise_on_error": True}):
        response = client.post(url + "/operations/configure", json={"fingerprint": state["fingerprint"], "attributes": attributes})
        assert response.status_code == 400 and response.json()["code"] == "INPUT_INVALID"
    assert client.get(url).json()["fingerprint"] == state["fingerprint"]


def test_auth_csrf_roles_revocation_and_audit(server):
    """Изменение роли немедленно отзывает старую session; viewer не может писать."""
    app, client = server
    assert client.get("/api/projects").status_code == 401
    response = login(client)
    assert "httponly" in response.headers["set-cookie"].lower()
    assert "samesite=strict" in response.headers["set-cookie"].lower()
    client.headers.pop("x-csrf-token")
    assert client.post("/api/projects", json={"id": "denied"}).status_code == 403
    login(client)
    assert client.post("/api/projects", json={"id": "origin"}, headers={"origin": "https://attacker.example"}).status_code == 403
    assert client.post("/api/projects", json={"id": "example"}).status_code == 200
    app.state.auth.create_user("reader", "test-reader-password", "viewer")
    login(client, "reader", "test-reader-password")
    assert client.get("/api/projects").status_code == 200
    assert client.post("/api/projects", json={"id": "denied"}).status_code == 403
    assert client.get("/api/admin/users").status_code == 403
    app.state.auth.set_access("reader", "planner", True, "operator")
    assert client.get("/api/projects").status_code == 401
    login(client, "reader", "test-reader-password")
    denied = client.post("/api/projects/example/operations/promote_model", json={
        "fingerprint": client.get('/api/projects/example').json()['fingerprint'],
        "attributes": {"state": "VALIDATED"}})
    assert denied.status_code == 403, denied.text
    login(client)
    assert client.patch("/api/admin/users/operator", json={"role": "viewer", "active": True}).json()["code"] == "LAST_ADMIN"
    serialized = json.dumps(client.get("/api/admin/audit").json())
    assert "test-password" not in serialized and "password_hash" not in serialized
    assert client.post("/api/session/logout").status_code == 200
    assert client.get("/api/projects").status_code == 401


def test_https_default_and_login_backoff(tmp_path):
    """HTTP не включается автоматически; password guessing имеет durable backoff."""
    auth = AuthStore(tmp_path)
    app = create_app(tmp_path, auth_store=auth, allowed_hosts=["testserver"])
    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
        assert client.get("/").json()["code"] == "HTTPS_REQUIRED"
    for _ in range(3):
        with pytest.raises(PlannerError, match="LOGIN_INVALID"):
            auth.login("unknown", "wrong", "127.0.0.1")
    with pytest.raises(PlannerError, match="LOGIN_THROTTLED"):
        auth.login("unknown", "wrong", "127.0.0.1")


def test_browser_job_edit_recheck_plots_and_portable_bundle(server, tmp_path):
    """Полный HTTP путь: snapshot → worker → inspector → ручная правка → запрет L3."""
    app, client = server
    login(client)
    assert client.post("/api/projects", json={"id": "science"}).status_code == 200
    fingerprint = client.get("/api/projects/science").json()["fingerprint"]
    from fixtures.antenna import demo_intent
    response = client.post("/api/projects/science/operations/configure", json={"fingerprint": fingerprint,
        "attributes": {"entity": demo_intent(scan_count=2).to_dict()}})
    assert response.status_code == 200, response.text
    fingerprint = response.json()["fingerprint"]
    response = client.post("/api/projects/science/operations/evaluate", json={"object_name": "antenna-demo", "fingerprint": fingerprint, "attributes": {}})
    assert response.status_code == 200, response.text
    job = response.json()["job"]
    assert "token" not in job
    run_worker(tmp_path, once=True)
    finished = client.get("/api/jobs").json()[0]
    assert finished["status"] == "COMPLETE", finished
    entity = client.get(f"/api/projects/science/objects/{finished['result_name']}").json()
    assert entity["feasible"]
    plot = client.get(f"/api/projects/science/objects/{finished['result_name']}/plot/schedule")
    assert plot.status_code == 200 and plot.content.startswith(b"\x89PNG")
    trace_url = f"/api/projects/science/objects/{finished['result_name']}/telemetry"
    catalogue = client.get(trace_url)
    assert catalogue.status_code == 200
    signals = {row["field"]: row for row in catalogue.json()["fields"]}
    assert signals["elevation_margin_deg"]["unit"] == "°"
    assert "battery_charge_ah" not in signals
    assert client.get(f"/api/projects/science/objects/{finished['result_name']}/plot/resources").status_code == 200
    assert client.get(f"/api/jobs/{job['id']}/artifacts/manifest.json").json()["journal_sha256"]
    assert client.get("/api/catalogue").json()["fields"]["Action"]["start_s"]
    current = client.get("/api/projects/science").json()
    schedule = entity["schedule"]
    edited = client.post("/api/projects/science/operations/edit", json={"object_name": schedule["name"], "fingerprint": current["fingerprint"],
                         "attributes": {"changes": [{"action_id": schedule["actions"][0]["name"], "patch": {"start_s": 0.0}}]}})
    assert edited.status_code == 200, edited.text
    assert edited.json()["result"]["status"] == "DRAFT"
    response = client.post("/api/projects/science/operations/simulate", json={"object_name": edited.json()["result"]["name"],
                           "fingerprint": edited.json()["fingerprint"], "attributes": {}})
    run_worker(tmp_path, once=True)
    assert app.state.jobs.get(response.json()["job"]["id"])["status"] == "FAILED"
    bundle = client.get("/api/projects/science/bundle").content
    with tarfile.open(fileobj=BytesIO(bundle), mode="r:gz") as archive:
        assert not any("auth.sqlite" in name or "session.key" in name for name in archive.getnames())
    imported = client.put("/api/projects/copy/bundle", content=bundle)
    assert imported.status_code == 200, imported.text
    assert client.get("/api/projects/copy/verify").json()["ok"]


def test_paths_upload_trash_optimistic_concurrency(server):
    """Traversal, native paths, outdated fingerprints не меняют проект."""
    app, client = server
    login(client)
    response = client.post("/api/projects", json={"id": "files"})
    fingerprint = response.json()["fingerprint"]
    assert client.put("/api/projects/files/files/readme.txt", content=b"first").status_code == 200
    assert client.get("/api/projects/files/files/readme.txt").content == b"first"
    token = client.delete("/api/projects/files/files/readme.txt").json()["restore_token"]
    assert client.post(f"/api/projects/files/restore/{token}").status_code == 200
    assert client.get("/api/projects/files/files/readme.txt").content == b"first"
    assert client.put("/api/projects/files/files/..%2F..%2Fsystem/session.key", content=b"bad").status_code == 400
    body = {"fingerprint": fingerprint, "attributes": {"scenario": {"config": {"egm_path": "/etc/passwd"}}}}
    response = client.post("/api/projects/files/operations/snapshot", json=body)
    assert response.json()["code"] == "CONFIG_PATH_FORBIDDEN"
    entity = {"type": "DataProduct", "name": "input", "format_id": "explicit-input-1.0", "data": {}}
    body = {"fingerprint": fingerprint, "attributes": {"entity": entity}}
    assert client.post("/api/projects/files/operations/configure", json=body).status_code == 200
    assert client.post("/api/projects/files/operations/configure", json=body).status_code == 409


def test_telemetry_inspector_hydrates_blobs_only_after_authorization(server):
    """Web summary видит externalized trace, основной project JSON остаётся компактным."""
    from mission_planner.app.manipulator import MissionPlanner
    from fixtures.antenna import demo_intent

    app, client = server
    assert client.get("/api/projects/lazy/objects/result/telemetry").status_code == 401
    project = app.state.store.create("lazy")
    project.add_item(demo_intent(scan_count=4))
    planner = MissionPlanner(project, artifact_store=app.state.store, payload_threshold_bytes=100)
    result = planner.evaluate(project.get_item("antenna-demo"))
    assert result.twin.telemetry == [] and result.twin.payload_refs
    app.state.store.save("lazy", project)
    login(client)
    url = f"/api/projects/lazy/objects/{result.name}"
    assert client.get("/api/projects/missing/objects/result/telemetry").status_code == 404
    report = client.get(url + "/telemetry").json()
    assert report["twin_success"] and report["fields"]
    elevation = next(f for f in report["fields"] if f["field"] == "elevation_margin_deg")
    assert sum(g["samples"] for g in elevation["groups"]) == 12
    assert client.get(url).json()["twin"]["telemetry"] == []
    assert client.get(url + "/plot/resources").content.startswith(b"\x89PNG")
