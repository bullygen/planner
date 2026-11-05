"""Lazy blobs проходят через настоящий MSB pipeline и переживают закрытие проекта."""

from mission_planner.app.manipulator import MissionPlanner
from mission_planner.scenarios.antenna.antennaarray import demo_intent
from mission_planner.storage.local_project_store import ProjectStore


def test_large_results_are_refs_and_rehydrate_after_reopen(tmp_path):
    """Даже принудительное externalize маленьких массивов сохраняет numerical output."""
    store = ProjectStore(tmp_path)
    project = store.create("lazy")
    project.add_item(demo_intent(scan_count=4))
    planner = MissionPlanner(project, artifact_store=store, payload_threshold_bytes=100)
    result = planner.evaluate(project.get_item("antenna-demo"))
    assert result.feasible and result.science.payload_refs
    assert result.science.inference == {}
    assert result.twin.telemetry == []
    assert result.twin.payload_refs
    materialized = planner.materialize(result)
    assert materialized.science.inference["covariance"]
    assert len(materialized.twin.telemetry) == 12
    store.save("lazy", project)
    reopened = store.open("lazy")
    rehydrated = MissionPlanner(reopened, artifact_store=store).materialize(reopened.get_item(result.name))
    assert rehydrated.to_dict() == materialized.to_dict()
    assert store.verify("lazy")["ok"]
