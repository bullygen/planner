"""Регрессия моделей: заданные outcomes и tiny CAS, без загрузки нейросетей."""

import sys
from copy import deepcopy
from types import SimpleNamespace as NS

import pytest

from planner.domain import DatasetManifest, ModelRegistryEntry
from planner.errors import PlannerError
from planner.plugins.training.core.storage import publish_json, publish_records
from planner.plugins.training.graph_transformer.evaluation.production_comparison import (
    prepare_previous,
    regression_metrics,
    run_previous,
    verify_holdouts,
)
from planner.storage.local_project_store import ProjectStore
from tests.planner.training.graph_transformer.evaluation.test_outer_benchmark import DEFINITIONS, FRONT, configuration, ranking, records


def planner_fixture(tmp_path):
    store = ProjectStore(tmp_path / "data")
    project = store.create("comparison")
    return NS(project=project, artifact_store=store, run_directory=tmp_path / "run")


def register_previous(planner, name="prior", role="l1", dataset="d"):
    from tests.fixtures.benchmark import admission_evidence, save_benchmark
    evidence = admission_evidence(role, model_hash=name + '-weights', dataset_hash=dataset, versions={'code': 'old'})
    benchmark = save_benchmark(planner, evidence)
    previous = ModelRegistryEntry(name=name, state="PRODUCTION", contract={"weights_sha256": evidence["model_hash"],
        "training_dataset_id": dataset, "supported_scenarios": ["antennaarray"]},
        benchmark={"roles": {role: {**evidence, "results_ref": benchmark.provenance["results_ref"],
            "summary_ref": next(ref.to_dict() for ref in benchmark.artifacts if ref.role == "benchmark-summary")}}})
    planner.project.add_item(previous)
    return previous


def test_selection_pins_role_weights_settings_and_does_not_ignore_existing_model(tmp_path, monkeypatch):
    planner = planner_fixture(tmp_path)
    candidate = ModelRegistryEntry(name="candidate")
    dataset = DatasetManifest(name="dataset", manifest={"dataset_id": "d", "supported_scenarios": ["antennaarray"]})
    config = configuration()
    assert prepare_previous(planner, candidate, dataset, config) is None
    assert config["previous_production"]["status"] == "not_available"
    register_previous(planner, "other-role", role="l2")
    previous = register_previous(planner)
    original = planner.artifact_store.read_artifact
    def read(project, reference):
        assert reference.role == 'benchmark-summary', 'Selecting previous model must not load full results'
        return original(project, reference)
    monkeypatch.setattr(planner.artifact_store, 'read_artifact', read)
    selected = prepare_previous(planner, candidate, dataset, config)
    assert selected.name == previous.name and config["previous_production"]["weights_sha256"] == "prior-weights"
    assert set(config["previous_production"]["approved_configuration"]) == {"learned_outer", "generations", "population"}
    register_previous(planner, "second")
    with pytest.raises(PlannerError, match="PREVIOUS_MODEL_AMBIGUOUS"):
        prepare_previous(planner, candidate, dataset, configuration())
    assert prepare_previous(planner, candidate, dataset, config).name == "prior"
    previous.benchmark["roles"]["l1"]["configuration"]["population"] = 8
    planner.project.set_item(previous.name, previous)
    with pytest.raises(PlannerError, match="PREVIOUS_MODEL_EVIDENCE_INVALID"):
        prepare_previous(planner, candidate, dataset, config)


def test_previous_front_regression_is_not_compensated_by_speed():
    rows = records()
    for row in rows:
        row["previous"] = deepcopy(row["classical"])
        row["learned"]["wall_s"] = .00001
    rows[0]["learned"]["front"] = [{"objectives": {"cost": 1., "science": .5}}]
    result = regression_metrics(rows, ranking(), DEFINITIONS, configuration(), {"status": "evaluated"})
    assert not result["passed"] and not result["gates"]["all_classical_fronts_covered"]
    assert "cost_improvement" not in result["gates"]


@pytest.mark.parametrize("change", ["train", "different_ref"])
def test_dataset_revision_requires_same_holdout_instances(tmp_path, change):
    planner = planner_fixture(tmp_path)
    previous = register_previous(planner, dataset="old")
    reference = publish_json(planner, "instance", {"fixture": True}).to_dict()
    rows = [{"instance_id": "a", "family_id": "family", "split": "test", "reference": reference}]
    index, _ = publish_records(planner, "instances-index", rows)
    manifest = {"dataset_id": "old", "family_splits": {"family": "test"}}
    ref = publish_json(planner, "dataset-manifest", manifest)
    old = DatasetManifest(name="old-data", manifest=manifest, artifacts=[index, ref])
    planner.project.add_item(old)
    current = DatasetManifest(name="new-data", manifest={"dataset_id": "new"})
    selected = [{**rows[0], "instance_ref": reference}]
    verify_holdouts(planner, previous, current, selected)
    if change == "train":
        rows[0]["split"] = "train"
        replacement, _ = publish_records(planner, "instances-index", rows)
        old.artifacts = [replacement, ref]
        planner.project.set_item(old.name, old)
    else:
        selected[0]["instance_ref"] = {**reference, "sha256": "changed"}
    with pytest.raises(PlannerError, match="PREVIOUS_HOLDOUT_MISMATCH"):
        verify_holdouts(planner, previous, current, selected)


def test_previous_l1_uses_own_settings_and_same_intent_without_torch(monkeypatch, tmp_path):
    from tests.planner.antenna.test_antenna_state import checked_plan

    from planner.domain import ExperimentIntent
    from planner.plugins.training.graph_transformer.evaluation import outer_benchmark
    planner = planner_fixture(tmp_path)
    planner.control = None
    planner.progress = None
    previous = register_previous(planner)
    dataset = DatasetManifest(name="dataset", manifest={"dataset_id": "d"})
    config = configuration()
    prepare_previous(planner, ModelRegistryEntry(name="candidate"), dataset, config)
    parent = checked_plan(monkeypatch)
    intent = ExperimentIntent(name="fixture", scenario=parent.scenario, goals=parent.goals)
    from planner import MissionPlanner
    from planner.plugins.training.graph_transformer.data.instance_contract import build_instance
    planner.registry = MissionPlanner(planner.project, artifact_store=planner.artifact_store, run_directory=planner.run_directory).registry
    reference = publish_json(planner, "instance", build_instance(planner, intent, instance_id="a", family_id="a", split="test"))
    rows = [{"instance_id": "a", "family_id": "a", "split": "test", "instance_ref": reference.to_dict()}]
    monkeypatch.setitem(sys.modules, "planner.plugins.training.graph_transformer.inference.engine", NS(ModelBundle=lambda *args: NS(), infer_schedule=None))
    calls = []
    def method(planner, entry, bundle, received, variables, settings, directory, name):
        calls.append((entry.name, received.to_dict(), settings["population"], directory.name, name))
        return {"front": FRONT}
    monkeypatch.setattr(outer_benchmark, "run_method", method)
    config["population"] = 12
    report = run_previous(planner, previous, dataset, rows, config, tmp_path / "comparison")
    assert report["status"] == "evaluated" and rows[0]["previous"]["front"] == FRONT
    assert calls == [("prior", intent.to_dict(), 4, "previous", "learned")]


def test_public_l2_benchmark_completes_previous_comparison_and_resumes(monkeypatch, tmp_path):
    from tests.planner.antenna.test_antenna_state import checked_plan

    from planner import MissionPlanner
    from planner.domain import ExperimentIntent
    from planner.plugins.scheduler.optimization import gds_adapter
    from planner.plugins.training.graph_transformer.evaluation import benchmark, model_diagnostics, production_comparison
    base = planner_fixture(tmp_path)
    planner = MissionPlanner(base.project, artifact_store=base.artifact_store, run_directory=base.run_directory)
    register_previous(planner, role="l2")
    plan = checked_plan(monkeypatch)
    plan.scenario.config['objectives'] = [dict(name=key, source='science', metric=key, **value) for key, value in DEFINITIONS.items()]
    indexed = []
    for name, split in (("a", "test"), ("b", "test"), ("ood", "ood_test")):
        intent = ExperimentIntent(name=name, scenario=plan.scenario, goals=plan.goals)
        from planner.plugins.training.graph_transformer.data.instance_contract import build_instance
        ref = publish_json(planner, "instance", build_instance(planner, intent, instance_id=name, family_id=name, split=split))
        indexed.append(dict(instance_id=name, family_id=name, split=split, reference=ref.to_dict()))
    ref, _ = publish_records(planner, "instances-index", indexed)
    dataset = DatasetManifest(name="dataset", manifest={"dataset_id": "d"}, artifacts=[ref])
    entry = ModelRegistryEntry(name="candidate", contract={"weights_sha256": "new", "training_dataset_id": "d",
                                                         "trained_stages": ["simulator_value_training"]})
    planner.project.add_item(dataset)
    planner.project.add_item(entry)
    calls = []
    def infer(planner, entry, intent, config, **kwargs):
        calls.append((entry.name, intent.name))
        result = plan.clone()
        is_ood = intent.name == "ood"
        result.diagnostics["learned"] = {"fallback": {"used": is_ood}, "ood": {"detected": is_ood}}
        return result
    monkeypatch.setitem(sys.modules, "planner.plugins.training.graph_transformer.inference.engine", NS(ModelBundle=lambda *args: NS(), infer_schedule=infer))
    monkeypatch.setattr(production_comparison, "software_manifest", lambda **kwargs: {"fixture": True})
    monkeypatch.setattr(benchmark, "ranking_benchmark", lambda *args: ranking())
    monkeypatch.setattr(model_diagnostics, "evaluate_model_diagnostics", lambda *args, **kwargs: {"measured_test_family_coverage": True})
    spec = planner.registry.get('scheduler', 'gds').spec
    fake_scheduler = lambda **kwargs: NS(spec=spec, plan=lambda *args: plan.clone(),
        check=lambda value, **kwargs: value, repair=lambda value, feedback: value)
    monkeypatch.setattr(gds_adapter, "GdsScheduler", fake_scheduler)
    monkeypatch.setattr(benchmark, "evaluate_plan", lambda *args, **kwargs: {
        "structural_feasible": True, "simulation_success": True, "objectives": {"cost": 2., "science": 1.}})
    config = dict(configuration(), role="l2", inference={"mode": "teacher_assist"})
    from msb_arch.errors import HandlerError

    def forbidden(*args):
        pytest.fail("Invalid split limits reached model loading")
    with monkeypatch.context() as patch:
        patch.setattr(sys.modules["planner.plugins.training.graph_transformer.inference.engine"], "ModelBundle", forbidden)
        for quota in (0, True, 1.5):
            with pytest.raises(HandlerError, match="0119_BENCHMARK_CONFIG_INVALID"):
                planner.benchmark(entry, dataset=dataset.name, configuration={**config, "split_limits": {"test": quota, "ood_test": 1}})
    result = planner.benchmark(entry, dataset=dataset.name, configuration=config)
    assert result.metrics["gates"]["previous_production_noninferiority"]
    assert result.metrics["previous_production"]["entry"] == "prior"
    assert len(calls) == 6 and len(result.records) == 3
    assert result.metrics["baseline_comparisons"] == 2
    assert all(row["previous"]["objectives"] == row["learned"]["objectives"] for row in result.records)
    planner.benchmark(entry, dataset=dataset.name, configuration=config)
    assert len(calls) == 6  # Завершённые методы не считают заново даже tiny fixture.
