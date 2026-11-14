"""F0–F4: антенный L3 без науки и отдельный лабораторный контракт L4."""

import pytest

from mission_planner.app.fidelity import assess_fidelity, validate_policy
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import (
    Action,
    BlockContract,
    Goals,
    MissionProject,
    ObservationGoal,
    ScheduleCandidate,
)
from mission_planner.domain.hierarchy import configuration_hash
from mission_planner.domain.plans import freeze_selection, insert_block
from mission_planner.errors import PlannerError
from mission_planner.physics.statistics.statistics import binomial_interval
from mission_planner.plugins.scheduler.checker import check_schedule
from mission_planner.plugins.twin.uncertainty import assess_ensemble
from mission_planner.scenarios.antenna.antennaarray import demo_intent


@pytest.fixture
def workflow():
    intent = demo_intent(scan_count=2)
    project = MissionProject(name="uncertainty")
    project.add_item(intent)
    planner = MissionPlanner(project)
    return planner, planner.evaluate(intent)


def test_service_duration_is_not_lost_science_exposure(workflow):
    planner, evaluation = workflow
    plan = evaluation.schedule.clone()
    plan.goals.add(ObservationGoal(name="idle", target_id="service", kind="idle", duration_s=25., resources=[]))
    plan.actions.append(Action(name="idle", goal_id="idle", target_id="service", kind="idle", duration_s=25., start_s=0., resources=[]))
    plan = check_schedule(plan, dynamics=True)
    result = assess_ensemble(plan, planner.registry, {"seed": 4, "samples_per_stratum": 1})
    assert result["planned_exposure_s"] == 50.
    assert result["success_probability"] == 1
    assert result["cvar_exposure_loss"] == 0.
    assert result['science_enabled'] is False
    assert result['exposure_scope'] == 'L3_observation_execution'
    assert all(row['science'] is None for row in result['samples'])


def test_adaptive_cache_and_simultaneous_confidence(workflow):
    planner, evaluation = workflow
    twin = planner.registry.resolve("twin", evaluation.schedule.scenario)
    original, calls = twin.simulate_nominal, []
    def counted(*args, **kwargs):
        calls.append(kwargs.get("seed"))
        return original(*args, **kwargs)
    twin.simulate_nominal = counted
    policy = {"confidence": .95, "stages": [{"tier": "F2", "samples_per_stratum": 2},
                                           {"tier": "F3", "samples_per_stratum": 4},
                                           {"tier": "F4", "samples_per_stratum": 6}],
              "minimum_tier": "F4", "success_probability_threshold": .999}
    result = assess_fidelity(evaluation.schedule, planner.registry, {"seed": 43}, policy)
    assert len(calls) == 7  # F1 + шесть реализаций, без повторения первых двух/четырёх.
    assert result["twin_calls"] == 7
    assert result["fidelity"] == "F4" and result["n_runs"] == result["new_runs"] == 6
    assert [h["new_runs"] for h in result["fidelity_history"]] == [2, 2, 2]
    assert result["success_interval"] == binomial_interval(6, 6, 1 - .05 / 3)
    assert result["decision"] == "inconclusive" and result["stopping_reason"] == "stage_budget_exhausted"
    assert result["confidence"] == .95
    assert result["sampling_protocol"]["common_random_numbers"]


def test_precision_stop_and_raw_engineering_margins(workflow):
    planner, evaluation = workflow
    config = {"seed": 44, "margins": [{"name": "elevation", "field": "elevation_margin_deg", "lower": 0., "unit": "deg"},
                                      {"name": "missing", "field": "unknown", "lower": 0., "unit": "K"}]}
    result = assess_fidelity(evaluation.schedule, planner.registry, config,
        {"stages": [{"tier": "F2", "samples_per_stratum": 2}, {"tier": "F3", "samples_per_stratum": 8}],
         "target_interval_width": 1.})
    assert result["fidelity"] == "F2" and result["stopping_reason"] == "precision_reached"
    actual = min(row["elevation_margin_deg"] for row in evaluation.twin.telemetry)
    assert set(result["margin_quantiles"]["elevation"]["values"].values()) == {actual}
    assert result["cvar_margin"]["elevation"]["value"] == pytest.approx(actual)
    assert result["cvar_margin"]["missing"]["value"] is None
    assert result["margin_quantiles"]["missing"]["available_probability_mass"] == 0


def test_frozen_fault_revalidates_physics_without_reusing_certificate(workflow):
    planner, evaluation = workflow
    source = evaluation.schedule
    contract = BlockContract(name="contract", validated_config_hashes=[configuration_hash(source.scenario)])
    node = freeze_selection(source, [a.name for a in source.actions], name="frozen", contract=contract)
    empty = ScheduleCandidate(name="empty", scenario=source.scenario.clone(), goals=Goals(name="goals"))
    placed = check_schedule(insert_block(empty, node, min(a.start_s for a in source.actions), {}, name="placed"), dynamics=True)
    before = placed.to_dict()
    config = {"seed": 5, "samples_per_stratum": 1, "fault_strata": [{"name": "outage", "probability": 1.,
                "changes": [{"path": ["stations", 0, "available"], "value": False}]}]}
    result = assess_ensemble(placed, planner.registry, config)
    assert result["success_probability"] == 0.
    assert result["failure_mode_counts"] == {"STATION_UNAVAILABLE": 1}
    assert placed.to_dict() == before
    changed = assess_ensemble(placed, planner.registry, config | {"remove_failed_stations": True})
    assert "BLOCK_CONTENT_CHANGED" in changed["failure_mode_counts"]


def test_explicit_science_requirement_is_part_of_success():
    from application.test_science_degradation import fixture
    plan, registry = fixture()
    result = assess_ensemble(plan, registry, {"seed": 6, "samples_per_stratum": 1,
        "science_requirements": [{"metric": "duration", "relation": "min", "threshold": 10000, "unit": "s"}]})
    assert result["samples"][0]["execution_success"]
    assert result["success_probability"] == 0.
    assert result["failure_mode_counts"] == {"SCIENCE_CRITERION:duration": 1}


@pytest.mark.parametrize('adaptive', [False, True])
@pytest.mark.parametrize('partial', [False, True])
def test_science_requirement_needs_selected_l4_before_any_simulation(adaptive, partial):
    from application.test_science_degradation import fixture
    plan, registry = fixture()
    plan.scenario.profile.science = ''
    if not partial:
        plan.scenario.profile.observation = ''
    plan = check_schedule(plan)
    config = {'seed': 6, 'science_requirements': [
        {'metric': 'duration', 'relation': 'min', 'threshold': 1., 'unit': 's'}]}
    with pytest.raises(PlannerError, match='SCIENCE_PROFILE_INCOMPLETE' if partial else 'SCIENCE_REQUIRED'):
        if adaptive:
            assess_fidelity(plan, registry, config, {'stages': [{'tier': 'F2', 'samples_per_stratum': 1}]})
        else:
            assess_ensemble(plan, registry, config | {'samples_per_stratum': 1})
    assert registry.resolve('twin', plan.scenario).calls == []


def test_robustness_objective_enters_actual_msb_evaluation():
    intent = demo_intent(scan_count=2)
    intent.scenario.config["robustness"] = {"configuration": {"seed": 7, "samples_per_stratum": 2}}
    intent.scenario.config["objectives"].append({"name": "reliability_lower", "source": "robustness", "metric": "success_interval",
                                                "bound": "lower", "direction": "max", "unit": "1"})
    project = MissionProject(name="robust-objective")
    project.add_item(intent)
    result = MissionPlanner(project).evaluate(intent)
    assert result.feasible
    assert result.objectives["reliability_lower"] == binomial_interval(2, 2)[0]
    assert result.robustness["n_runs"] == 2


def test_benchmark_counts_ensemble_calls(tmp_path):
    from mission_planner.plugins.training.graph_transformer.evaluation.benchmark import (
        CountingTwin,
        evaluate_plan,
    )
    from mission_planner.storage.local_project_store import ProjectStore
    intent = demo_intent(scan_count=2)
    intent.scenario.config["robustness"] = {"configuration": {"seed": 9, "samples_per_stratum": 3}}
    store = ProjectStore(tmp_path)
    planner = MissionPlanner(store.create("counted-ensemble"), artifact_store=store, run_directory=tmp_path / "run")
    plan = planner.registry.resolve("scheduler", intent.scenario).plan(intent)
    counting = CountingTwin(planner.registry.resolve("twin", intent.scenario))
    result = evaluate_plan(planner, plan, 9, counting)
    assert result["simulation_success"]
    assert counting.calls == 4  # Номинальный run и три реализации, всё в cost benchmark.
    assert result["robustness_ref"]


def test_invalid_adaptive_protocol_rejected_before_execution():
    with pytest.raises(PlannerError, match="FIDELITY_POLICY_INVALID"):
        validate_policy({"stages": [{"tier": "F2", "samples_per_stratum": 10}, {"tier": "F3", "samples_per_stratum": 5}]})
    with pytest.raises(PlannerError, match="FIDELITY_POLICY_INVALID"):
        validate_policy({"stages": [{"tier": "F4", "samples_per_stratum": True}]})
