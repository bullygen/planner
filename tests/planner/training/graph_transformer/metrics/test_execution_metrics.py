"""Метрики полученных L3 результатов: несколько чисел, без миссий и обучения."""

from types import SimpleNamespace as NS

import pytest

from planner.plugins.training.core.evaluation import execution_summary
from planner.plugins.training.graph_transformer.metrics.execution_metrics import (
    ExecutionAccumulator,
    measured_outcomes,
    size_strata,
)


def fixture(domain="spacecraft", success=True):
    goals = [NS(name="a", parameters={}), NS(name="b", parameters={}),
             NS(name="slew", parameters={"generated_transition": True})]
    plan = NS(snapshot=NS(domain=domain, config={}), goals=NS(get_items=lambda: goals), status="FEASIBLE")
    execution = NS(success=success, executed_actions=[NS(goal_id="a"), NS(goal_id="a"), NS(goal_id="slew")],
                   telemetry=[], final_state={}, provenance={"engine": {"plugin_id": "soap"}})
    return plan, execution


def test_completion_unique_requested_goals_and_soap_denominator():
    plan, execution = fixture(success=False)
    result = execution_summary(plan, execution)
    assert result["requested_goals"] == 2 and result["completed_goal_fraction"] == .5
    assert not result["fully_feasible"] and result["final_soap_success"] is False
    accumulator = ExecutionAccumulator()
    accumulator.add(result)
    accumulator.add(execution_summary(plan, None))
    assert accumulator.result()["final_SOAP_attempts"] == 1
    assert accumulator.result()["completed_goal_fraction_mean"] == .25
    assert measured_outcomes([{"measured_execution": accumulator.result()}]) == accumulator.result()


def test_resource_vectors_tables_and_margins_preserve_units():
    plan, execution = fixture()
    execution.telemetry = [
        {"storage_used_bytes": [10, 100], "battery_reserve_margin_ah": 2, "memory_free_bytes": 50},
        {"storage_used_bytes": [None, 120], "battery_reserve_margin_ah": -1, "memory_free_bytes": 30},
        {"table": "external", "storage_used_bytes": [900, 1000], "custom_margin": -123},
    ]
    execution.final_state = {"storage_used_bytes": [10, 120], "unlabelled": 7}
    result = execution_summary(plan, execution)
    assert result["trajectory"]["state:storage_used_bytes[0]"]["count"] == 1
    assert result["trajectory"]["state:storage_used_bytes[1]"]["maximum"] == 120
    assert result["trajectory"]["state:table:external:storage_used_bytes[0]"]["minimum"] == 900
    assert result["minimum_margins"]["state:battery_reserve_margin_ah"] == {"value": -1, "unit": "А·ч"}
    assert result["minimum_margins"]["state:memory_free_bytes"]["value"] == 30
    assert result["final_state"]["storage_used_bytes[1]"]["unit"] == "байт"
    assert result["final_state"]["unlabelled"]["unit"] is None
    assert not any("custom" in key for key in result["minimum_margins"])


def test_antenna_has_station_metrics_and_no_spacecraft_soap_or_resources():
    plan, execution = fixture("antennaarray")
    execution.telemetry = [{"station_id": "A", "elevation_margin_deg": 5, "battery_charge_ah": 100},
                           {"station_id": "B", "elevation_margin_deg": 2}]
    result = execution_summary(plan, execution)
    assert result["final_soap_success"] is None
    assert set(result["trajectory"]) == {"station:A:elevation_margin_deg", "station:B:elevation_margin_deg"}
    assert result["minimum_margins"]["station:A:elevation_margin_deg"]["value"] == 5


@pytest.mark.parametrize("snapshot", ["spacecraft", "svlbi", "laboratory"])
def test_training_summary_does_not_drop_extra_rotors_or_assume_a_spacecraft(snapshot):
    """Учебная сводка читает все роторы L3, не распространяя модель КА на иной прибор."""
    plan, execution = fixture(snapshot)
    execution.telemetry = [{"rw_12": -5, "wheel_12_margin_nms": 2},
                           {"rw_12": -8, "wheel_12_margin_nms": -1}]
    execution.final_state = {"rw_12": -8, "wheel_12_margin_nms": -1}
    result = execution_summary(plan, execution)
    if snapshot == "laboratory":
        assert result["trajectory"] == result["minimum_margins"] == {}
        assert result["final_state"]["rw_12"]["unit"] is None
    else:
        assert result["minimum_margins"]["state:wheel_12_margin_nms"] == {"value": -1, "unit": "Н·м·с"}
        assert result["trajectory"]["state:rw_12"]["minimum"] == -8
        assert result["final_state"]["rw_12"] == {"value": -8, "unit": "Н·м·с"}


def test_size_strata_report_observed_quality_and_do_not_zero_missing_metrics():
    def outcome(metric, success=True):
        return {"wall_s": 1., "structural_feasible": True, "simulation_success": success,
                "objectives": metric, "search": None}
    rows = [{"split": "test", "n_goals": 4, "n_nodes": 6, "gds": outcome({"science": 2})},
            {"split": "test", "n_goals": 4, "n_nodes": 6, "gds": outcome(None, False)},
            {"split": "ood_test", "n_goals": 20, "n_nodes": 22, "gds": outcome({"science": 9})}]
    result = size_strata(rows, ["gds"])
    assert len(result) == 2
    assert result[0]["methods"]["gds"]["success_fraction"] == .5
    assert result[0]["methods"]["gds"]["objectives"]["science"] == {"count": 1, "minimum": 2, "maximum": 2, "mean": 2}


def test_l2_failed_execution_retains_measurements_and_externalizes_plan(monkeypatch, tmp_path):
    from tests.fixtures.antenna import checked_plan

    from planner import MissionPlanner
    from planner.domain import DynamicConstraintFeedback, TwinRunResult
    from planner.plugins.training.core.storage import read_json
    from planner.integration import evaluate_plan
    from planner.storage.local_project_store import ProjectStore
    plan = checked_plan(monkeypatch)
    store = ProjectStore(tmp_path / "data")
    project = store.create("metrics")
    planner = MissionPlanner(project, artifact_store=store, run_directory=tmp_path / "run")
    execution = TwinRunResult(name="failed", schedule=plan, success=False,
                              feedback=DynamicConstraintFeedback(name="feedback"),
                              telemetry=[{"station_id": "A", "elevation_margin_deg": -2}])
    twin = NS(simulate_nominal=lambda *args: execution)
    result = evaluate_plan(planner, plan, 1, twin, requested_goal_ids=iter(['target']))
    assert result["execution_summary"]["requested_goals"] == 1
    assert "plan" not in result and read_json(planner, result["plan_ref"])["name"] == plan.name
    assert result["objectives"] is None and result["simulation_success"] is False
    assert result["execution_summary"]["minimum_margins"]["station:A:elevation_margin_deg"]["value"] == -2
