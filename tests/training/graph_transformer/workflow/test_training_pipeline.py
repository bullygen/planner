"""Реальные GDS/L3/L4 labels, MSB pipeline, безопасный checkpoint и split isolation."""

import pytest

from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import ScenarioGeneratorConfig
from mission_planner.errors import PlannerError
from mission_planner.plugins.training.core.storage import by_role, iter_records, read_json
from mission_planner.plugins.training.graph_transformer.data.episodes import unpack_masks
from mission_planner.plugins.training.graph_transformer.data.production import generate_instances
from mission_planner.storage.local_project_store import ProjectStore


def generator_config():
    """Разные горизонты — разные families; размер validation покрывает train."""
    from astrometry.ariadna_cases import scientific_intent
    families = []
    for index, split in enumerate(('train', 'validation', 'test', 'ood_test')):
        intent = scientific_intent(scan_count=2)
        intent.scenario.horizon_s += 5. * index
        families.append({'family_id':split, 'split':split, 'instances':1, 'seed':index,
                         'intent':intent.to_dict(), 'objective_names':['sigma_ut1']})
    return {"generation": {"max_instances": 4, "families": families},
            "teacher": {"restarts": 2}, "perturbations": {"per_plan": 1, "seed": 7, "move_slots": 1},
            "selection": {"max_rollouts": 12, "per_instance": 1}, "simulation": {"workers": 2}, "science": {"enabled": True, "workers": 2},
            "dataset": {"max_pairs_per_instance": 8}}


@pytest.fixture(scope="module")
def dataset_workflow(tmp_path_factory):
    directory = tmp_path_factory.mktemp("training-pipeline")
    store = ProjectStore(directory)
    project = store.create("training")
    planner = MissionPlanner(project, artifact_store=store, run_directory=directory / "run")
    source = planner.configure(project, entity=ScenarioGeneratorConfig(name="families", config=generator_config()).to_dict())
    dataset = planner.dataset(source)
    return planner, source, dataset



def planning_intent():
    """A real antenna model with an engineering objective; no L4 is required by this test."""
    from fixtures.antenna import demo_intent
    intent = demo_intent(scan_count=2)
    intent.scenario.config['gds'] = {'iterations': 12, 'restarts': 1, 'repair_steps': 12}
    intent.scenario.config['objectives'] = [{'name': 'elevation_margin', 'source': 'telemetry',
        'metric': 'elevation_margin_deg', 'reduction': 'min', 'direction': 'max', 'unit': 'deg'}]
    return intent


def planning_generator_config():
    config = generator_config()
    for index, family in enumerate(config['generation']['families']):
        intent = planning_intent()
        intent.scenario.horizon_s += 5. * index
        family['intent'] = intent.to_dict()
        family['objective_names'] = ['elevation_margin']
    config['teacher']['restarts'] = 2
    config['selection']['per_instance'] = 2
    config['simulation']['workers'] = 1
    config['science'] = {'enabled': False, 'workers': 1}
    return config


@pytest.fixture(scope='module')
def planning_dataset_workflow(tmp_path_factory):
    directory = tmp_path_factory.mktemp('training-planning-pipeline')
    store = ProjectStore(directory)
    project = store.create('training-planning')
    planner = MissionPlanner(project, artifact_store=store, run_directory=directory / 'run')
    source = planner.configure(project, entity=ScenarioGeneratorConfig(
        name='families', config=planning_generator_config()).to_dict())
    return planner, source, planner.dataset(source)


def test_dataset_is_msb_pipeline_with_measured_labels(dataset_workflow):
    planner, source, dataset = dataset_workflow
    manifest = dataset.manifest
    assert manifest["splits"] == {"train": 4, "validation": 4, "test": 4, "ood_test": 4}
    assert manifest["prefix_count"] == 48
    assert manifest["ranking_pair_count"] > 0
    assert "objective:sigma_ut1" in manifest["target_normalization"]
    episodes = [read_json(planner, row["reference"]) for row in iter_records(planner, by_role(dataset, "episodes-index"))]
    assert any(episode["simulation_success"] is True for episode in episodes)
    assert any(episode["simulation_success"] is None for episode in episodes)
    assert all(unpack_masks(e["valid_action_masks"]).shape[0] == len(e["teacher_actions"]) for e in episodes)
    assert manifest["normalization"]["node"]["count"] == 6  # 2 goals + 3 resources + global, одна train family
    assert all(any(operation in str(row) for row in planner.journal.entries)
               for operation in ("generate_training_instances", "solve_teacher", "simulate_training", "build_dataset"))
    assert source.config == generator_config()
    planner.artifact_store.save(planner.project.name, planner.project)
    assert planner.artifact_store.open(planner.project.name).get_item(dataset.name).manifest == manifest


def test_seed_changes_cannot_hide_family_split_leakage(tmp_path):
    store = ProjectStore(tmp_path); project = store.create("leakage")
    planner = MissionPlanner(project, artifact_store=store, run_directory=tmp_path / "run")
    configuration = generator_config()["generation"]
    from astrometry.ariadna_cases import scientific_intent
    for family in configuration["families"]:
        family['intent'] = scientific_intent(scan_count=2).to_dict()
    with pytest.raises(PlannerError, match="TRAINING_SPLIT_LEAKAGE"):
        generate_instances(planner, configuration)


def test_solver_budget_and_profile_changes_cannot_hide_holdout(tmp_path):
    from mission_planner.domain import DatasetManifest
    from mission_planner.plugins.training.graph_transformer.data.production import physical_identity
    from mission_planner.plugins.training.graph_transformer.workflow.aggregation import (
        validate_aggregation_inputs,
    )
    from fixtures.antenna import demo_intent
    store = ProjectStore(tmp_path)
    planner = MissionPlanner(store.create("solver-leakage"), artifact_store=store, run_directory=tmp_path / "run")
    source = demo_intent(scan_count=2)
    modified = source.clone()
    modified.name = "renamed"
    modified.scenario.seed = modified.seed = 951
    modified.scenario.config["gds"]["iterations"] = 10
    modified.scenario.config["gds"]["restarts"] = 4
    modified.scenario.profile.name = "new-profile"
    modified.scenario.profile.scheduler = "learned"
    modified.scenario.config["learned_scheduler"] = {"model_id": "another-model"}
    modified.decisions = {"preferred_starts_s": {"scan-0": 80.}}
    assert physical_identity(source) == physical_identity(modified)
    heldout = generate_instances(planner, {"max_instances": 1, "families": [{"family_id": "held", "split": "test",
        "instances": 1, "seed": 1, "intent": source.to_dict()}]})
    proposed = generate_instances(planner, {"max_instances": 1, "families": [{"family_id": "fresh-name", "split": "train",
        "instances": 1, "seed": 2, "intent": modified.to_dict()}]})
    base = DatasetManifest(name="holdout", manifest={"family_splits": {"held": "test"}}, artifacts=heldout.artifacts)
    with pytest.raises(PlannerError, match="TRAINING_SPLIT_LEAKAGE"):
        validate_aggregation_inputs(planner, base, proposed)
    changed_physics = source.clone()
    changed_physics.scenario.config["stations"][0]["settle_s"] += 1
    assert physical_identity(source) != physical_identity(changed_physics)


def test_supervised_stages_resume_compare_and_collect_unregistered_candidates(planning_dataset_workflow):
    pytest.importorskip("torch")
    planner, _, dataset = planning_dataset_workflow
    configuration = {"stages": [{"name": name, "epochs": 1} for name in (
                         "gds_imitation_pretrain", "simulator_value_training", "pairwise_ranking")],
                     "max_training_steps": 2, "max_validation_steps": 2, "shuffle_buffer": 10, "cpu_threads": 1,
                     "seed": 13, "learning_rate": 1e-3, "gradient_clip_norm": 1., "weight_decay": .01,
                     "architecture": {"hidden_size": 32, "layers": 1, "attention_heads": 2, "feedforward_size": 64, "dropout": 0.}, "max_parameters": 2000000}
    result = planner.train(dataset, configuration=configuration)
    assert result.state == "COMPLETE"
    assert len(result.metrics["history"]) == 3
    assert all(row["train"]["samples"] > 0 and row["validation"]["samples"] > 0 for row in result.metrics["history"])
    repeat = planner.train(dataset, configuration=configuration)
    assert repeat.metrics["history"] == result.metrics["history"]
    assert by_role(repeat, "model-weights").sha256 == by_role(result, "model-weights").sha256
    from mission_planner.plugins.training.graph_transformer.model.model_artifacts import (
        candidate_from_training,
    )
    entry = candidate_from_training(planner, result)
    assert entry.state == "EXPERIMENTAL"
    assert entry.contract["hard_constraints_external"]
    assert entry.contract["supported_scenarios"] == ["antennaarray"]
    # Все три режима используют реальный GDS repair, а не network feasibility.
    from mission_planner.plugins.training.graph_transformer.inference.engine import (
        ModelBundle,
        infer_schedule,
    )
    from mission_planner.plugins.training.graph_transformer.model.graph import build_graph
    from mission_planner.plugins.training.graph_transformer.model.network import tensor_graph
    intent = planning_intent()
    intent.scenario.config["objectives"] = intent.scenario.config["objectives"][:1]
    bundle = ModelBundle(planner, entry)
    for mode in ("neural_proposal_gds_repair", "neural_guided_search", "teacher_assist"):
        planned = infer_schedule(planner, entry, intent, {"mode": mode, "max_expansions": 4, "max_repairs": 1,
                                 "teacher_restarts": 1, "policy_weight": 0.5, "objective_preference": {"objective:elevation_margin": 1.}}, bundle=bundle)
        assert planned.status == "FEASIBLE"
        assert planned.diagnostics["learned"]["repair_calls"] in ((0, 1) if mode == "teacher_assist" else (1,))
        assert not planned.diagnostics["learned"]["fallback"]["used"]
    unknown = intent.clone()
    unknown.goals.get_items()[0].kind = "unseen_action"
    fallback = infer_schedule(planner, entry, unknown, {"mode": "neural_proposal_gds_repair", "max_expansions": 4}, bundle=bundle)
    assert fallback.status == "FEASIBLE"
    assert fallback.diagnostics["learned"]["ood"]["detected"]
    assert fallback.diagnostics["learned"]["fallback"]["used"]
    with pytest.raises(PlannerError, match="MODEL_TYPE_OOD"):
        tensor_graph(build_graph(unknown), entry.contract["normalization"], entry.contract["type_vocabulary"])
    intent.scenario.sandbox = False
    with pytest.raises(PlannerError, match="MODEL_NOT_APPROVED"):
        infer_schedule(planner, entry, intent, {"mode": "neural_proposal_gds_repair", "max_expansions": 4}, bundle=bundle)
    benchmark = planner.benchmark(result, dataset=dataset.name, configuration={
        "confidence": .95, "minimum_test_families": 2, "max_instances": 8, "max_ranking_pairs": 20,
        "maximum_failure_increase": .05, "minimum_cost_reduction": .05, "minimum_ranking_gain": .01,
        "minimum_structural_feasible_fraction": 1.,
        "objective_absolute_tolerance": {"elevation_margin": 1e-6}, "ranking_preference": {"objective:elevation_margin": 1.},
        "inference": {"mode": "neural_proposal_gds_repair", "max_expansions": 4}})
    assert not benchmark.metrics["passed"]  # один test family и OOD tiny training не доказывают готовность
    assert not benchmark.metrics["gates"]["enough_test_families"]
    assert benchmark.metrics["intervals"]["new_failure_probability"]["interval"][1] > 0
    assert benchmark.records and benchmark.records[0]["gds"]["simulation_success"]
    response = planner.register_model(result, benchmark=benchmark.name, raise_on_error=False)
    assert not response.ok and "MODEL_BENCHMARK_FAILED" in response.error
    new_configuration = {"generation": {"max_instances": 1, "families": [
        {"family_id": "new-training", "split": "train", "instances": 1, "seed": 781,
         "intent": planning_intent().to_dict(), "objective_names": ["elevation_margin"]}]}}
    generator = planner.configure(planner.project, entity=ScenarioGeneratorConfig(name="new-families", config=new_configuration).to_dict())
    instances = planner.generate_training_instances(generator)
    selection = {"max_ensemble_parameters": 2000000, "max_instances": 1, "max_proposals_per_model": 2,
                 "max_rollouts": 2, "seed": 91, "selection_priority": ["disagreement", "window_boundary"],
                 "window_boundary_s": 100., "search": {"mode": "neural_guided_search", "max_expansions": 4, "policy_weight": 0.5,
                 "objective_preference": {"objective:elevation_margin": 1.}}}
    expanded = planner.dataset_aggregation(dataset, instances=instances.name, models=[result.name], configuration=selection,
                                          simulation={"workers": 1}, science={"enabled": False, "workers": 1})
    assert expanded.manifest["episode_count"] > dataset.manifest["episode_count"]
    assert expanded.manifest["normalization"]["node"]["count"] == 2 * dataset.manifest["normalization"]["node"]["count"]
    assert expanded.manifest["splits"]["test"] == dataset.manifest["splits"]["test"]
    assert expanded.manifest["splits"]["validation"] == dataset.manifest["splits"]["validation"]
    before = [row for row in iter_records(planner, by_role(dataset, "episodes-index")) if row["split"] != "train"]
    after = [row for row in iter_records(planner, by_role(expanded, "episodes-index")) if row["split"] != "train"]
    assert before == after
    # Переназванный validation instance не становится разрешённым train sample.
    new_configuration["generation"]["families"][0]['intent'] = planning_generator_config()['generation']['families'][1]['intent']
    generator = planner.configure(planner.project, entity=ScenarioGeneratorConfig(name="leaky-families", config=new_configuration).to_dict())
    leaked = planner.generate_training_instances(generator)
    response = planner.dataset_aggregation(dataset, instances=leaked.name, models=[result.name], configuration=selection,
                                            simulation={"workers": 1}, raise_on_error=False)
    assert not response.ok and "TRAINING_SPLIT_LEAKAGE" in response.error
    second_training = planner.train(dataset, configuration={**configuration, "seed": 29})
    second_entry = candidate_from_training(planner, second_training)
    ensemble = planner.collect_model_plans(instances, models=[result.name, second_training.name], configuration={
        **selection, "max_ensemble_parameters": 4000000, "selection_priority": ["high_uncertainty"],
        "variance_thresholds": {"objective:elevation_margin": 0.}})
    rows = list(iter_records(planner, by_role(ensemble, "plans-index")))
    assert any(row["simulate"] for row in rows)
    values = [read_json(planner, row["reference"])["active_learning"] for row in rows]
    assert all(value["ensemble_variance"] is not None for value in values)
    assert any(value["ensemble_variance"]["objective:elevation_margin"] > 0 for value in values)
