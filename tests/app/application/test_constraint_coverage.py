"""§9.2: отчёт по сохранённым метаданным без физических расчётов."""

from planner.domain import ConstraintSpec, EngineProfile, Goals, MissionProject, ScenarioSnapshot, ScheduleCandidate
from planner.domain.plans import schedule_hash


def fixture():
    """Пустые метаданные; выставленный fixture check_level не запускает twin."""
    rule = ConstraintSpec(name="duration-rule", kind="hard", expression={"kind": "formula", "source": "duration > 0"},
                          owner="engineer", evidence_refs=["requirement:duration"], approval_state="released")
    scenario = ScenarioSnapshot(frame="ICRF", name="original", scenario="antennaarray", epoch_utc="2026-10-09T00:00:00Z",
        horizon_s=10., time_quantum_s=1., profile=EngineProfile(twin="antenna", observation="eop", science="fisher", name="profile"),
        config={"constraints": [rule.to_dict()]})
    project = MissionProject(name="coverage")
    project.add_item(scenario)
    plan = ScheduleCandidate(name="plan", scenario=scenario.clone(), goals=Goals(name="goals"),
                             status="FEASIBLE", diagnostics={"check_level": "dynamics"})
    plan.checked_hash = schedule_hash(plan)
    return project, scenario, rule, plan


def test_http_report_requires_login_and_is_available_to_viewer(tmp_path):
    from fastapi.testclient import TestClient
    from aps_app.adapters.web.api import create_app
    app = create_app(tmp_path, allow_insecure_lan=True, allowed_hosts=["testserver"])
    app.state.auth.create_user("admin", "password-for-test-only", "admin", bootstrap=True)
    app.state.auth.create_user("reader", "password-for-viewer-only", "viewer")
    from planner.storage.local_project_store import ProjectStore
    store = ProjectStore(tmp_path)
    saved = store.create("coverage")
    _, scenario, _, _ = fixture()
    saved.add_item(scenario); store.save(saved.name, saved)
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
        assert client.get("/static/constraint_coverage.js").status_code == 200
    assert store.open(saved.name).fingerprint() == before
