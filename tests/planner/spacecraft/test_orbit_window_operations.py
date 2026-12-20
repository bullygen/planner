"""Короткий OEM и MSB операции выбора эпохи; без native SOAP и нагрузочных тестов."""

from pathlib import Path

import pytest
from msb_arch.errors import HandlerError

from planner.plugins.twin.spacecraft.soap_adapter.orbit_files import artifact_orbit_payload
from planner import MissionPlanner
from planner.runtime.registry import default_registry
from planner.domain import ExperimentIntent, PlanEvaluation, ScheduleCandidate, ScienceEvaluation
from planner.plugins.outer.spacecraft.orbit_windows import materialize_window
from tests.fixtures.interferometry import demo_intent
from planner.storage.local_project_store import ProjectStore
from tests.planner.spacecraft.test_orbit_files import orbit_fixture


@pytest.fixture
def workflow(tmp_path):
    orbit_fixture(tmp_path)
    store = ProjectStore(tmp_path / "data")
    project = store.create("window-test")
    source = store.project_path(project.name) / "files" / "orbit.oem"
    source.write_bytes((tmp_path / "original.oem").read_bytes())
    intent = demo_intent(scan_count=1)
    intent.snapshot.horizon_s = 10.
    intent.snapshot.config["objectives"] = [{"name": "image", "source": "planning", "metric": "target_count", "unit": "1", "direction": "max"},
                                             {"name": "cost", "source": "execution", "metric": "cost", "unit": "1", "direction": "min"}]
    project.add_item(intent)
    planner = MissionPlanner(project, artifact_store=store, run_directory=tmp_path / "run")
    search = planner.run_task(intent, orbit_path="orbit.oem", search_start_utc="2020-01-01T00:00:00Z",
        source_id=next(g.target_id for g in intent.goals.get_items() if g.kind == 'science_scan'),
        search_end_utc="2020-01-01T00:00:30Z", max_mean_projection_m=10000., search_step_s=10., max_gap_s=11., task='search_orbit_windows')
    return planner, store, intent, search


def test_search_and_materialize_preserve_template_and_store_portable_orbit(workflow):
    planner, store, intent, search = workflow
    before = intent.to_dict()
    template = search.to_dict()
    assert len(search.candidates) == 3
    assert not intent.snapshot.profile.observation and not intent.snapshot.profile.science
    assert search.parameters['source_id'] == search.context['source_id']
    variant = planner.run_task(search, candidate_index=1, soap_step_s=1., task='materialize_orbit_window')
    assert variant.snapshot.epoch_utc == search.candidates[1]["epoch_utc"]
    assert variant.goals.to_dict() == intent.goals.to_dict() and intent.to_dict() == before
    assert variant.snapshot.config["sources"] == intent.snapshot.config["sources"]
    config = variant.snapshot.config
    assert "orbit_file" not in config["soap_payload"]["simulation"]
    assert "path" not in config["prepared_orbit"]
    assert config["soap_payload"]["forces"]["gravity_force"] is False
    payload = artifact_orbit_payload(config["soap_payload"], config["prepared_orbit"], store, planner.project.name)
    assert Path(payload["simulation"]["orbit_file"]).is_file()
    assert ExperimentIntent.from_dict(variant.to_dict()).to_dict() == variant.to_dict()
    first = variant.to_dict()
    other = materialize_window(search, store, planner.project.name, candidate_index=2, soap_step_s=2.)
    assert other.snapshot.epoch_utc == search.candidates[2]['epoch_utc']
    assert variant.to_dict() == first and search.to_dict() == template


def test_export_import_relocates_orbit_without_changing_snapshot(workflow, tmp_path):
    planner, store, _, search = workflow
    variant = planner.run_task(search, candidate_index=0, soap_step_s=1., task='materialize_orbit_window')
    store.save(planner.project.name, planner.project)
    bundle = store.export_bundle(planner.project.name, tmp_path / "project.tar.gz")
    destination = ProjectStore(tmp_path / "server-data")
    imported = destination.import_bundle("server-copy", bundle)
    restored = imported.get_item(variant.name)
    assert restored.snapshot.to_dict() == variant.snapshot.to_dict()
    config = restored.snapshot.config
    payload = artifact_orbit_payload(config["soap_payload"], config["prepared_orbit"], destination, imported.name)
    assert str(tmp_path / "server-data") in payload["simulation"]["orbit_file"]
    assert destination.verify(imported.name)["ok"]


def test_shared_registry_binds_twin_and_both_schedulers_to_project(workflow):
    from planner.runtime.engines.scheduling import selected_scheduler
    planner, store, intent, _ = workflow
    registry = default_registry()
    bound = MissionPlanner(planner.project, registry=registry, artifact_store=store).registry
    twin = bound.get("twin", "soap")
    assert twin.artifact_store is store and twin.project_id == planner.project.name
    for name in ('gds', 'windowed_gds'):
        model = intent.snapshot.clone()
        model.profile.scheduler = name
        scheduler = selected_scheduler(bound, model)
        local = scheduler.local if name == 'windowed_gds' else scheduler
        assert local.twin is twin
        assert scheduler is not bound.get('scheduler', name)
    assert registry.get("twin", "soap").artifact_store is None


def test_hash_and_relative_path_are_checked(workflow):
    planner, store, intent, search = workflow
    with pytest.raises(HandlerError, match="PATH_UNSAFE"):
        planner.run_task(intent, orbit_path="../objects/a", search_start_utc="2020-01-01T00:00:00Z",
            search_end_utc="2020-01-01T00:00:30Z", max_mean_projection_m=10000., search_step_s=10., max_gap_s=11., task='search_orbit_windows')
    path = store.project_path(planner.project.name) / search.artifacts["orbit"].relative_path
    path.write_text("altered")
    with pytest.raises(HandlerError, match="ORBIT_ARTIFACT_CHANGED"):
        planner.run_task(search, candidate_index=0, soap_step_s=1., task='materialize_orbit_window')


def test_short_comparison_uses_objectives_excludes_failure_and_resumes_cache(workflow, monkeypatch):
    planner, _, _, search = workflow
    calls = []
    def protocol_evaluator(self, obj, attributes):
        """Заданные метрики проверяют только сортировку и контракт, не качество неба."""
        index = obj.provenance["candidate_index"]
        calls.append(index)
        return self.keep(PlanEvaluation(name="fixture-evaluation", feasible=index != 2,
            schedule=ScheduleCandidate(name="fixture-plan-" + str(index), snapshot=obj.snapshot, goals=obj.goals),
            science=ScienceEvaluation(name="fixture-science", fidelity="protocol_fixture"),
            objectives={"image": float(index + 1), "cost": float(index + 1)} if index != 2 else {},
            objective_units={"image": "1", "cost": "1"} if index != 2 else {}))
    monkeypatch.setattr(planner.operation_implementations()["evaluate"], "_evaluate_experimentintent", protocol_evaluator)
    first = planner.run_task(search, candidate_indices=[0, 1, 2], soap_step_s=1., task='compare_orbit_windows')
    assert calls == [0, 1, 2]
    assert first.results["feasible_count"] == 2
    assert {r["candidate_index"] for r in first.results["front"]} == {0, 1}
    assert not first.results["records"][2]["feasible"]
    second = planner.run_task(search, candidate_indices=[0, 1, 2], soap_step_s=1., task='compare_orbit_windows')
    assert calls == [0, 1, 2] and second.to_dict() == first.to_dict()


def test_preparation_budget_and_invalid_index_are_local_errors(workflow):
    planner, _, _, search = workflow
    with pytest.raises(HandlerError, match="ORBIT_CANDIDATE_INVALID"):
        planner.run_task(search, candidate_index=-1, soap_step_s=1., task='materialize_orbit_window')
    with pytest.raises(HandlerError, match="ORBIT_GRID_BUDGET"):
        planner.run_task(search, candidate_index=0, soap_step_s=.1, max_rows=10, task='materialize_orbit_window')
