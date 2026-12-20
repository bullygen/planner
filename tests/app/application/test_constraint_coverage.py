"""§9.2: отчёт по сохранённым метаданным без физических расчётов."""

from tests.fixtures.procedures import coverage_input as fixture


def test_http_report_requires_login_and_is_available_to_viewer(tmp_path):
    from fastapi.testclient import TestClient
    from aps_app.adapters.web.api import create_app
    app = create_app(tmp_path, allow_insecure_lan=True, allowed_hosts=["testserver"])
    app.state.auth.create_user("admin", "password-for-test-only", "admin", bootstrap=True)
    app.state.auth.create_user("reader", "password-for-viewer-only", "viewer")
    from planner.storage.local_project_store import ProjectStore
    store = ProjectStore(tmp_path)
    saved = store.create("coverage")
    _, snapshot, _, _ = fixture()
    saved.add_item(snapshot); store.save(saved.name, saved)
    before = store.open(saved.name).fingerprint()
    url = "/api/projects/coverage/constraint-coverage?object_name=original"
    with TestClient(app) as client:
        assert client.get(url).status_code == 401
        login = client.post("/api/session/login", json={"username": "reader", "password": "password-for-viewer-only"})
        assert login.status_code == 200
        response = client.get(url)
        assert response.status_code == 200, response.text
        assert response.json()["counts"]["revalidation_required"] == 1
        assert client.get(url + "&page_size=201").status_code == 400
        assert client.get('/workbench/').status_code == 200
    assert store.open(saved.name).fingerprint() == before
