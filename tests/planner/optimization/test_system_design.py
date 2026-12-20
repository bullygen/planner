"""L1 меняет исходный опыт; результат проходит реальные антенную L2 и L3."""

from copy import deepcopy

import pytest
from tests.fixtures.observing_system import observing_system

from planner.errors import PlannerError
from planner.plugins.experiment.design.bindings import bind_system
from planner.plugins.experiment.design.variables import normalize_variables, variant_definition
from planner.plugins.experiment.design.search import SystemDesignEvaluator
from planner.plugins.experiment.system_search_tasks import design_candidate
from planner.plugins.outer.optimization.nsga import DecisionCodec, EvaluationCache


def duration_variable(low=10.0, high=25.0):
    return {
        "name": "integration_s",
        "bounds": [low, high],
        "step": 5.0,
        "targets": [{"path": ["observations", 0, "duration_s"]}],
    }


def evaluator(tmp_path, variables=None):
    planner, source, system = observing_system()
    planner.run_directory = tmp_path
    search = SystemDesignEvaluator(
        planner, bind_system(planner, system), variables or [duration_variable()], tmp_path, repair_limit=0
    )
    return planner, source, system, search


def test_proposal_rebuilds_goals_and_preserves_original_project(tmp_path):
    planner, source, _, search = evaluator(tmp_path)
    before = planner.project.to_dict()
    requested = DecisionCodec(search.intent, search.decisions).decode([24.0])
    result = search(requested)
    assert result.feasible and result.twin.success
    assert result.schedule.goals.get("common-first").duration_s == 25.0
    assert result.provenance["system_design"]["values"] == {"integration_s": 25.0}
    assert planner.project.to_dict() == before
    source_file, payload, sha = search.candidate(
        {
            "schedule": result.schedule.name,
            "objectives": result.objectives,
            "objective_units": result.objective_units,
        }
    )
    assert source_file.is_file() and sha
    assert payload["bindings"]["data"]["inputs"][source.name]["snapshot"] == source.to_dict()
    assert payload["bindings"]["data"]["system"]["observations"][0]["duration_s"] == 25.0
    assert payload["bindings"]["provenance"]["binding_hash"] != search.bound.provenance["binding_hash"]


def test_illegal_combination_is_rejected_without_fabricated_metrics(tmp_path):
    _, _, _, search = evaluator(tmp_path, [duration_variable(30.0, 60.0)])
    result = search(DecisionCodec(search.intent, search.decisions).decode([60.0]))
    assert not result.feasible and result.twin is None and result.science is None
    assert result.objectives == {}
    assert result.provenance["rejection"]["stage"] == "composition"


def test_declaration_and_evaluation_criteria_cannot_be_changed_by_l1(tmp_path):
    _, _, _, search = evaluator(tmp_path)
    changed = search.intent.clone()
    changed.snapshot.config["objectives"][0]["direction"] = "min"
    with pytest.raises(PlannerError, match="SYSTEM_DESIGN_CHANGED"):
        search(changed)


def test_cache_rechecks_physical_external_inputs(tmp_path):
    _, _, _, search = evaluator(tmp_path)
    current = {"file": "original"}
    real_call = search.evaluation_inputs

    def manifest(intent):
        return {"native": real_call(intent), "external": dict(current)}

    search.evaluation_inputs = manifest
    cache = EvaluationCache(tmp_path / "cache", versions={"test": 1})
    proposal = DecisionCodec(search.intent, search.decisions).decode([25.0])
    first, key = cache.evaluate(proposal, search)
    second, repeated = cache.evaluate(proposal, search)
    assert repeated == key and first.to_dict() == second.to_dict()
    current["file"] = "changed"
    _, other = cache.evaluate(proposal, search)
    assert other != key


def test_native_limits_still_reject_a_composition_that_is_structurally_valid(tmp_path):
    _, _, _, search = evaluator(tmp_path)
    result = search(DecisionCodec(search.intent, search.decisions).decode([10.0]))
    assert not result.feasible and not result.objectives and result.science is None
    assert any(row.code == "0354_DURATION" for row in result.schedule.violations)


def test_selected_station_subset_is_used_by_the_native_program(tmp_path):
    planner, source, system = observing_system()
    extra = deepcopy(source.snapshot.config["stations"][0])
    extra["station_id"] = "fourth"
    source.snapshot.config["stations"].append(extra)
    system.data["components"].append(
        {"id": "fourth", "title": "Fourth", "kind": "antenna", "roles": ["carrier", "instrument"]}
    )
    system.data["model_bindings"].append(
        {"component_id": "fourth", "input_ref": source.name, "object_id": "station:fourth"}
    )
    for row in system.data["observations"]:
        row["instrument_ids"] = [*row["instrument_ids"], "fourth"]
    participant = system.data["observations"][0]["instrument_ids"][0]
    search = SystemDesignEvaluator(
        planner,
        bind_system(planner, system),
        [{"name": "station", "kind": "participant", "component_id": participant}],
        tmp_path,
        repair_limit=0,
    )
    result = search(DecisionCodec(search.intent, search.decisions).decode([0.0]))
    assert result.feasible and result.twin.success
    removed = next(
        row["object_id"].removeprefix("station:")
        for row in system.data["model_bindings"]
        if row["component_id"] == participant
    )
    assert all(
        removed not in goal.resources and len(goal.resources) == 3
        for goal in result.schedule.goals.get_items()
    )


def test_simulator_failure_propagates_and_is_not_saved_as_an_infeasible_candidate(tmp_path, monkeypatch):
    _, _, _, search = evaluator(tmp_path)
    from planner import MissionPlanner

    original = MissionPlanner.__init__

    def unavailable(self, *args, **kwargs):
        original(self, *args, **kwargs)

        def fail(*args, **kwargs):
            raise PlannerError("PHYSICAL_INPUT_UNAVAILABLE", "Missing physical data")

        self.evaluate = fail

    monkeypatch.setattr(MissionPlanner, "__init__", unavailable)
    with pytest.raises(PlannerError, match="PHYSICAL_INPUT_UNAVAILABLE"):
        search(DecisionCodec(search.intent, search.decisions).decode([15.0]))
    assert not (tmp_path / "candidates").exists()


@pytest.mark.parametrize(
    "path",
    [
        ["snapshot", "config", "objectives", 0, "weight"],
        ["snapshot", "config", "module_parameters", "gds", "iterations"],
        ["snapshot", "seed"],
    ],
)
def test_criteria_solver_and_random_seed_are_not_physical_parameters(path):
    _, source, system = observing_system()
    with pytest.raises(PlannerError, match="SYSTEM_DESIGN_INVALID"):
        normalize_variables(
            system.data,
            {source.name: source.to_dict()},
            [
                {
                    "name": "protected",
                    "bounds": [0.0, 10.0],
                    "targets": [{"input_ref": source.name, "path": path}],
                }
            ],
        )


def test_numeric_parameters_of_the_selected_external_simulator_are_supported():
    _, source, system = observing_system()
    snapshot = source.to_dict()
    twin = snapshot["snapshot"]["profile"]["twin"]
    snapshot["snapshot"]["config"]["module_parameters"] = {twin: {"gain": 2.0}}
    raw = [
        {
            "name": "gain",
            "bounds": [1.0, 3.0],
            "targets": [
                {"input_ref": source.name, "path": ["snapshot", "config", "module_parameters", twin, "gain"]}
            ],
        }
    ]
    specs = normalize_variables(system.data, {source.name: snapshot}, raw)
    _, inputs, _ = variant_definition(system.data, {source.name: snapshot}, specs, {"gain": 3.0})
    assert inputs[source.name]["snapshot"]["config"]["module_parameters"][twin]["gain"] == 3.0
    assert snapshot["snapshot"]["config"]["module_parameters"][twin]["gain"] == 2.0


def test_participant_mask_changes_only_selected_observations():
    _, source, system = observing_system()
    participant = system.data["observations"][0]["instrument_ids"][0]
    original = deepcopy(system.data)
    specs = normalize_variables(
        system.data,
        {source.name: source.to_dict()},
        [
            {
                "name": "station",
                "kind": "participant",
                "component_id": participant,
                "observation_ids": ["common-first"],
            }
        ],
    )
    value, _, _ = variant_definition(system.data, {source.name: source.to_dict()}, specs, {"station": False})
    assert participant not in value["observations"][0]["instrument_ids"]
    assert participant in value["observations"][1]["instrument_ids"]
    assert system.data == original


def test_search_select_and_recompile_use_the_same_public_tasks(tmp_path):
    planner, source, system = observing_system()
    planner.run_directory = tmp_path
    original_source, original_system = source.to_dict(), system.to_dict()
    result = planner.run_task(
        system,
        task="optimize_experiment_system",
        variables=[duration_variable()],
        parameters={"generations": 1, "population": 4},
        repair_limit=0,
    )
    assert result.results["front"] and result.results["feasible_count"] >= 1
    payload = design_candidate(planner, result)
    selected = planner.run_task(result, task="select_experiment_design", index=0)
    assert selected.provenance["input_form"] == "experiment_system"
    assert selected.data["observations"][0]["duration_s"] == payload["values"]["integration_s"]
    again = planner.run_task(selected, task="evaluate_experiment_system", repair_limit=0)
    assert again.feasible and again.objectives == payload["evaluation"]["objectives"]
    assert planner.project.get_item(source.name).to_dict() == original_source
    assert planner.project.get_item(system.name).to_dict() == original_system


def choose_lower_bound(intent, context):
    """Минимальный внешний L1 использует прежний функциональный API."""
    codec = DecisionCodec(intent, context.inputs["variables"])
    measured = context.evaluate(codec.decode(codec.lower))
    return context.front([measured])


def test_external_functional_l1_preserves_two_identical_but_distinct_model_inputs(tmp_path):
    from tests.fixtures.coordinated_cases import coordinated_system

    from planner import MissionPlanner
    from planner.domain import MissionProject
    from planner.integration import Module, notebook_plugins

    original, system = coordinated_system()
    original.project.get_item("network-b").snapshot.config = deepcopy(
        original.project.get_item("network-a").snapshot.config
    )
    outer = Module("choose-bound", "L1", choose_lower_bound, ("system-design",))
    planner = MissionPlanner(original.project, plugins=notebook_plugins(outer), run_directory=tmp_path)
    result = planner.run_task(
        system,
        task="optimize_experiment_system",
        engine=outer.name,
        variables=[duration_variable(20.0, 25.0)],
        repair_limit=0,
    )
    payload = design_candidate(planner, result)
    restored = MissionProject.from_dict(payload["project"])
    assert payload["evaluation"]["feasible"]
    receipts = payload["evaluation"]["twin"]["provenance"]["model_results"]
    assert len(receipts) == 2
    for receipt in receipts.values():
        assert restored.get_item(receipt["name"]).success
    selected = planner.run_task(result, task="select_experiment_design")
    assert len({row["input_ref"] for row in selected.data["model_bindings"]}) == 2


def test_changing_one_field_does_not_follow_python_container_aliases():
    _, source, system = observing_system()
    # Один общий список был намеренно использован автором в двух местах.
    window = [60.0, 90.0]
    system.data["observations"][0]["window_s"] = window
    system.data["observations"][1]["window_s"] = window
    snapshots = {source.name: source.to_dict()}
    specs = normalize_variables(
        system.data,
        snapshots,
        [
            {
                "name": "start",
                "bounds": [60.0, 70.0],
                "targets": [{"path": ["observations", 0, "window_s", 0]}],
            }
        ],
    )
    changed, _, _ = variant_definition(system.data, snapshots, specs, {"start": 70.0})
    assert changed["observations"][0]["window_s"] == [70.0, 90.0]
    assert changed["observations"][1]["window_s"] == window


def test_candidate_dependent_external_manifest_is_not_confused_with_changed_original_inputs(tmp_path):
    from planner.runtime.extensions import ApplicationPlugin
    from planner import MissionPlanner

    original, source, system = observing_system()
    revision = {"file": "stable"}

    def inputs(intent):
        return {**revision, "settle": intent.snapshot.config["stations"][0]["settle_s"]}

    plugins = (
        *original.registry.application_plugins(),
        ApplicationPlugin(name="physical-input-test", evaluation_inputs=inputs),
    )
    planner = MissionPlanner(original.project, plugins=plugins, run_directory=tmp_path)
    variable = {
        "name": "settle",
        "bounds": [2.0, 3.0],
        "step": 0.5,
        "targets": [{"input_ref": source.name, "path": ["snapshot", "config", "stations", 0, "settle_s"]}],
    }
    result = planner.run_task(
        system,
        task="optimize_experiment_system",
        variables=[variable],
        parameters={"generations": 1, "population": 4},
        repair_limit=0,
    )
    assert result.results["front"]
    search = SystemDesignEvaluator(planner, bind_system(planner, system), [variable], tmp_path / "changed")
    revision["file"] = "changed"
    with pytest.raises(PlannerError, match="EVALUATION_INPUT_CHANGED"):
        search.evaluation_inputs(search.intent)


@pytest.mark.parametrize("criterion", ["system_design", "../criterion"])
def test_extrema_result_is_selected_by_explicit_criterion(tmp_path, criterion):
    planner, source, system = observing_system()
    source.snapshot.config["objectives"][0]["name"] = criterion
    planner.run_directory = tmp_path
    result = planner.run_task(
        system,
        task="optimize_experiment_system",
        mode="extrema",
        variables=[duration_variable(20.0, 25.0)],
        parameters={"generations": 1, "population": 4},
        repair_limit=0,
    )
    saved = design_candidate(planner, result, objective=criterion)
    selected = planner.run_task(result, task="select_experiment_design", objective=criterion)
    assert selected.data["observations"][0]["duration_s"] == saved["values"]["integration_s"]
    directory = tmp_path / "system-design" / result.provenance["system_design"]["directory"]
    assert not (directory / "criterion").exists()
    assert len(list((directory / "search").glob("objective-*"))) == 3
    with pytest.raises(PlannerError, match="SYSTEM_DESIGN_INVALID"):
        design_candidate(planner, result)


def test_child_design_keeps_native_workspace_and_pinned_model_inputs(tmp_path,monkeypatch):
    planner, _, _, search = evaluator(tmp_path)
    planner.engine_context.simulator_work_directory = tmp_path/'job'
    planner.engine_context.model_inputs = {'soap':{'test':{'sha256':'a'*64}}}
    original = planner.child_planner
    children = []

    def capture(*args, **options):
        child = original(*args, **options)
        children.append(child)
        return child

    monkeypatch.setattr(planner, 'child_planner', capture)
    search(search.intent)
    child, = children
    context = child.engine_context
    assert context.run_directory.parent == tmp_path
    assert context.simulator_work_directory == tmp_path / 'job'
    assert context.model_inputs == planner.engine_context.model_inputs
    assert context.model_inputs['soap'] is not planner.engine_context.model_inputs['soap']
    assert context.cancelled()
    assert not planner.engine_context.cancelled()


def test_selected_design_rebinds_joint_inputs_without_rewriting_external_station_keys(tmp_path):
    from tests.fixtures.coordinated_cases import coordinated_system

    planner, system = coordinated_system()
    planner.run_directory = tmp_path
    participants = {'network-a': {'input_ref': 'network-b'}, 'network-b': {'label': 'network-b'}}
    system.data['joint_science'] = {
        'observation': 'workflow_observation', 'science': 'workflow_science',
        'config': {'participants': deepcopy(participants)},
    }
    result = planner.run_task(system, task='optimize_experiment_system', variables=[duration_variable(20., 25.)],
                              parameters={'generations': 1, 'population': 4}, repair_limit=0)
    selected = planner.run_task(result, task='select_experiment_design')
    refs = {row['input_ref'] for row in selected.data['model_bindings']}
    rebound = selected.data['joint_science']['config']['participants']
    assert rebound.keys() == participants.keys()
    assert rebound['network-b'] == participants['network-b']
    target = rebound['network-a']['input_ref']
    assert target in refs
    assert planner.project.get_item(target).provenance['system_design_input']['input_ref'] == 'network-b'
    assert system.data['joint_science']['config']['participants'] == participants
