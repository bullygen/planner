"""Версии кэша на малых файлах и искусственном evaluator, без физических прогонов."""

import json
import os
from pathlib import Path

import pytest

from mission_planner.app import provenance
from soap_adapter.provenance import soap_manifest
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.app.registry import EngineRegistry, engine_spec, implementation_manifest
from mission_planner.domain import MissionProject, PlanEvaluation, ScheduleCandidate
from mission_planner.errors import PlannerError
from mission_planner.plugins.outer.optimization.nsga import EvaluationCache
from mission_planner.scenarios.antenna.antennaarray import demo_intent
from mission_planner.storage.local_project_store import ProjectStore, atomic_json, file_digest


@pytest.fixture(autouse=True)
def isolated_soap(tmp_path, monkeypatch):
    """Реальная установленная эфемерида не читается ни в одном из этих тестов."""
    root = tmp_path / "soap"
    (root / "build").mkdir(parents=True)
    (root / "data/Files").mkdir(parents=True)
    (root / "build/soap").write_bytes(b"fake-native-v1")
    (root / "data/Files/ephemeris.txt").write_text("fixture-v1")
    atomic_json(root / "status.json", {"active": {"commit": "fixture", "installed_at": "old"}})
    monkeypatch.setenv("MISSION_PLANNER_SOAP_ROOT", str(root))
    monkeypatch.setenv("MISSION_PLANNER_DATA", str(tmp_path / "app-data"))
    monkeypatch.setattr("mission_planner.scenarios.runtime_provenance.soap_data_root", lambda *_: root / "data")
    return root


@pytest.fixture
def custom_registry(tmp_path, monkeypatch):
    helper = tmp_path / "helper.py"
    helper.write_text("coefficient = 1\n")
    original = provenance.metadata.version
    monkeypatch.setattr(provenance.metadata, "version", lambda name: "1.0" if name == "fixture-dependency" else original(name))

    class CustomScience:
        """Тест регистрации; модель наблюдений не запускается."""

        SCENARIOS = ("antennaarray",)
        PLUGIN_VERSION = "2.3"
        IMPLEMENTATION_FILES = {"helper": helper}
        IMPLEMENTATION_PACKAGES = ("fixture-dependency",)

        def __init__(self):
            self.spec = engine_spec(type(self), "science", "fixture")

        def infer(self, dataset):
            raise AssertionError('Тест происхождения не должен исполнять научную модель')

    registry = EngineRegistry()
    registry.register(CustomScience())
    return registry, helper


def fake_evaluation(intent):
    """Произвольная тестовая величина, не заявленная физическая/science метрика."""
    schedule = ScheduleCandidate(name="fixture-plan", scenario=intent.scenario, goals=intent.goals)
    return PlanEvaluation(name="fixture-evaluation", schedule=schedule, feasible=False)


@pytest.mark.parametrize("change", ["helper", "config", "package", "binary", "asset", "asset_added", "asset_deleted"])
def test_same_input_hits_but_changed_dependency_misses(tmp_path, monkeypatch, isolated_soap, custom_registry, change):
    registry, helper = custom_registry
    engine = registry.get("science", "fixture")
    intent = demo_intent(scan_count=1)
    calls = []

    def evaluate(candidate):
        calls.append(candidate.name)
        return fake_evaluation(candidate)

    def cached():
        return EvaluationCache(tmp_path / "evaluations", versions=provenance.software_manifest(registry=registry))

    before = cached().evaluate(intent, evaluate)
    assert cached().evaluate(intent, evaluate)[1] == before[1]
    assert len(calls) == 1
    if change == "helper":
        state = helper.stat()
        helper.write_text("coefficient = 2\n")
        os.utime(helper, ns=(state.st_atime_ns, state.st_mtime_ns))
    elif change == "config":
        engine.spec.config = {"fixture": 2}
    elif change == "package":
        original = provenance.metadata.version
        monkeypatch.setattr(provenance.metadata, "version", lambda name: "2.0" if name == "fixture-dependency" else original(name))
    elif change == "binary":
        (isolated_soap / "build/soap").write_bytes(b"fake-native-v2")
    elif change == "asset":
        (isolated_soap / "data/Files/ephemeris.txt").write_text("fixture-v2")
    elif change == "asset_added":
        (isolated_soap / "data/Files/new.txt").write_text("new fixture")
    else:
        (isolated_soap / "data/Files/ephemeris.txt").unlink()
    after = cached().evaluate(intent, evaluate)
    assert before[1] != after[1]
    assert len(calls) == 2
    assert engine.spec.plugin_version == "2.3"


def test_cached_hash_streams_and_refreshes_same_size_file(tmp_path, monkeypatch):
    path = tmp_path / "native.so"
    path.write_bytes(b"a" * 2048)
    original = provenance.file_digest
    reads = []

    def record(path):
        reads.append(path)
        return original(path)

    monkeypatch.setattr(provenance, "file_digest", record)
    monkeypatch.setattr(Path, "read_bytes", lambda _: pytest.fail("Whole-file allocation is forbidden"))
    initial = provenance.content_hash(path)
    assert provenance.content_hash(path) == initial and len(reads) == 1
    state = path.stat()
    path.write_bytes(b"b" * 2048)
    os.utime(path, ns=(state.st_atime_ns, state.st_mtime_ns))
    assert provenance.content_hash(path) != initial and len(reads) == 2


def test_concurrent_change_rejected(tmp_path, monkeypatch):
    path = tmp_path / "racing.dat"
    path.write_bytes(b"initial")
    original = provenance.file_digest

    def mutate(path):
        value = original(path)
        path.write_bytes(b"replacement")
        return value

    monkeypatch.setattr(provenance, "file_digest", mutate)
    with pytest.raises(PlannerError, match="PROVENANCE_INPUT_CHANGED"):
        provenance.content_hash(path)


def test_portable_files_and_missing_dependency(tmp_path, custom_registry):
    registry, helper = custom_registry
    engine = registry.get("science", "fixture")
    before = registry.provenance()
    copy = tmp_path / "relocated.py"
    copy.write_text(helper.read_text())
    type(engine).IMPLEMENTATION_FILES = {"helper": copy}
    assert registry.provenance() == before
    type(engine).IMPLEMENTATION_FILES = {"missing": tmp_path / "absent.py"}
    with pytest.raises(FileNotFoundError):
        implementation_manifest(type(engine))


def test_soap_linked_assets_are_hashed_and_cycle_rejected(tmp_path, isolated_soap):
    external = tmp_path / "versioned-assets"
    external.mkdir()
    (external / "table.txt").write_text("first")
    (isolated_soap / "data/Files/linked").symlink_to(external, target_is_directory=True)
    before = soap_manifest(isolated_soap, data_root=isolated_soap / 'data')
    assert "linked/table.txt" in before["actual_assets_sha256"]
    (external / "table.txt").write_text("second")
    assert soap_manifest(isolated_soap, data_root=isolated_soap / 'data') != before
    (external / "cycle").symlink_to(isolated_soap / "data/Files", target_is_directory=True)
    from soap_adapter import SoapAdapterError
    with pytest.raises(SoapAdapterError, match="PROVENANCE_ASSET_CYCLE"):
        soap_manifest(isolated_soap, data_root=isolated_soap / 'data')


def test_registry_order_and_transient_installation_dates_do_not_change_version(tmp_path, isolated_soap):
    from mission_planner.app.registry import default_registry
    registry = default_registry()
    before = provenance.software_manifest(registry=registry)
    registry.engines = dict(reversed(list(registry.engines.items())))
    atomic_json(isolated_soap / "status.json", {"active": {"commit": "fixture", "installed_at": "new", "published_at": "new"}})
    assert provenance.software_manifest(registry=registry) == before


def test_bound_outer_uses_each_project_registry_and_rejects_stale_checkpoint(tmp_path, custom_registry):
    registry, helper = custom_registry
    project = MissionProject(name="first")
    intent = demo_intent(scan_count=1)
    project.add_item(intent)
    # Пользовательский registry не обязан заменять все стандартные движки.
    first = MissionPlanner(project, artifact_store=ProjectStore(tmp_path / "one"))
    first.registry.register(registry.get("science", "fixture"))
    second = MissionPlanner(MissionProject(name="second"), registry=first.registry,
                            artifact_store=ProjectStore(tmp_path / "two"))
    outer = first.registry.get("outer", "nsga")
    second_outer = second.registry.get("outer", "nsga")
    assert second_outer is not outer
    second.registry.get("outer", "nsga").spec = second_outer.spec.clone()
    second_outer.spec.config = {"fixture": "second"}
    assert outer.version_provider() != second_outer.version_provider()
    variables = [{"kind": "preferred_start", "goal_id": "scan-0", "bounds": [60., 75.]}]
    directory = tmp_path / "search"
    expected = outer.optimize(intent, variables, fake_evaluation, directory, generations=1, population=4)

    def forbidden(_):
        pytest.fail("Unchanged checkpoint must not evaluate or simulate")

    assert outer.optimize(intent, variables, forbidden, directory, generations=1, population=4) == expected
    helper.write_text("coefficient = 2\n")
    with pytest.raises(PlannerError, match="CHECKPOINT_MISMATCH"):
        outer.optimize(intent, variables, forbidden, directory, generations=1, population=4)


def test_soap_context_stable_after_lazy_creation_and_rebound_between_projects(tmp_path, monkeypatch):
    monkeypatch.delenv("MISSION_PLANNER_SOAP_ROOT")
    one = MissionPlanner(MissionProject(name="one"), artifact_store=ProjectStore(tmp_path / "one"))
    twin = one.registry.get("twin", "soap")
    before = twin.provenance_inputs()
    assert twin._simulator is None
    simulator = twin.simulator  # Создаёт только пустой history каталог; native не запускается.
    assert simulator.data_root == (tmp_path / "one/system/simulators/soap").resolve()
    assert not simulator.root.is_relative_to(simulator.data_root)
    assert twin.provenance_inputs() == before
    two = MissionPlanner(MissionProject(name="two"), artifact_store=ProjectStore(tmp_path / "two"), registry=one.registry)
    second = two.registry.get("twin", "soap").simulator
    assert second.data_root == (tmp_path / "two/system/simulators/soap").resolve()
    assert second.root == simulator.root
    assert twin.simulator is simulator


def test_replay_version_gate_before_clone_and_empty_journal_roundtrip(tmp_path, isolated_soap):
    from mission_planner.app.replay import replay_run
    store = ProjectStore(tmp_path / "data")
    project = store.create("source")
    directory = store.project_path("source") / "runs" / "fixture"
    directory.mkdir()
    atomic_json(directory / "input-project.json", project.to_dict())
    atomic_json(directory / "output-project.json", project.to_dict())
    atomic_json(directory / "journal.json", [])
    atomic_json(directory / "manifest.json", {
        "versions": provenance.software_manifest(planner=MissionPlanner(project, artifact_store=store)),
        "journal_sha256": file_digest(directory / "journal.json")})
    report = replay_run(store, "source", "fixture", "same")
    assert report["same_output"] and not report["versions_changed"]
    (isolated_soap / "data/Files/ephemeris.txt").write_text("fixture-v2")
    with pytest.raises(PlannerError, match="VERSION_MISMATCH"):
        replay_run(store, "source", "fixture", "rejected")
    assert not store.project_path("rejected").exists()
    report = replay_run(store, "source", "fixture", "different", allow_version_change=True)
    assert report["versions_changed"]


def test_resume_rejects_changed_assets_before_operation(tmp_path, isolated_soap):
    from mission_planner.app.job_manager import JobManager
    from mission_planner.app.run_controller import execute_job
    store = ProjectStore(tmp_path / "data")
    project = store.create("source")
    intent = demo_intent(scan_count=1)
    project.add_item(intent)
    store.save("source", project)
    jobs = JobManager(store)
    job = jobs.enqueue("source", "evaluate", intent.name, {}, "fixture", project.fingerprint())
    claim = jobs.claim(job_id=job["id"])
    directory = store.project_path("source") / "runs" / job["id"]
    atomic_json(directory / "manifest.json", {
        "versions": provenance.software_manifest(planner=MissionPlanner(project, artifact_store=store))})
    (isolated_soap / "data/Files/ephemeris.txt").write_text("fixture-v2")
    execute_job(store.root, job["id"], claim["token"])
    result = jobs.get(job["id"])
    assert result["status"] == "FAILED" and "Версии изменились" in result["error"]
    assert json.loads((directory / "manifest.json").read_text())["state"] == "FAILED"
    assert json.loads((directory / "error.json").read_text())["code"] == "VERSION_MISMATCH"
    assert not (directory / "journal.json").exists()
