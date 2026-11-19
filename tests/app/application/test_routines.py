"""Применение процедур: метаданные, малые domains GDS и подменённый L3; без миссий."""

from types import SimpleNamespace

from planner.domain import EngineProfile, ExperimentIntent, Goals, RoutineDefinition, ScenarioSnapshot


SCHEMA = {"$schema": "https://json-schema.org/draft/2020-12/schema", "type": "object",
    "properties": {"duration_s": {"type": "number", "exclusiveMinimum": 0},
                   "action_parameters": {"type": "object"}, "resources": {"type": "array", "items": {"type": "string"}}},
    "required": ["duration_s"], "additionalProperties": False}


def fixture(scenario="antennaarray"):
    """Никакой генерации каталога, эфемерид или SOAP sandbox."""
    antenna = scenario == "antennaarray"
    profile = EngineProfile(name="profile", twin="antenna" if antenna else "soap",
        observation="eop" if antenna else "single_dish", science="fisher" if antenna else "single_dish_completion")
    snapshot = ScenarioSnapshot(frame="ICRF", name="snapshot", scenario=scenario, epoch_utc="2026-10-09T00:00:00Z",
        horizon_s=10., time_quantum_s=1., profile=profile, config={"sources": [
            {"source_id": "target", "ra_rad": 0., "dec_rad": 0., "frame": "ICRF"}],
            "stations": [{"station_id": "station", "initial_state": {"az_deg": 0., "el_deg": 30.}}],
            "scan_duration_range_s": [1., 10.]})
    intent = ExperimentIntent(name="intent", scenario=snapshot, goals=Goals(name="goals"))
    routine = RoutineDefinition(name="routine", kind="science_scan" if antenna else "engineering_hold",
        compiler_id="antenna_scan" if antenna else "soap_action", scenarios=[scenario], parameters_schema=SCHEMA,
        nominal_duration_model="explicit_duration_s", resource_effect_model="station_occupancy" if antenna else "spacecraft_resources",
        state_effect_model="antenna_drive_v3" if antenna else "soap_attitude",
        simulator_action="antenna_track" if antenna else "stop", science_hook="eop" if antenna else None,
        effects={"resources": ["station" if antenna else "spacecraft"]})
    engines = SimpleNamespace(resolve=lambda kind, context: SimpleNamespace(spec=SimpleNamespace(
        plugin_id=getattr(context.profile, kind), capabilities={"routine_conditions": True})))
    return intent, routine, engines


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
