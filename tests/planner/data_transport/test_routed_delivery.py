"""Адресные записи: разделение потока, копии, разные часы и неизвестные сведения."""

from copy import deepcopy
from unittest.mock import patch

import pytest
from tests.planner.spacecraft.test_delivery_clock import plan_with_clock

from planner.domain import DynamicConstraintFeedback, ExperimentIntent, TwinRunResult
from planner.plugins.parameters import ParameterRegistry, registry_product
from planner.plugins.science.spacecraft.coverage.delivery import (
    delivered_intervals,
    delivery_receipt,
    receiver_history_complete,
)
from planner.plugins.twin.spacecraft.spacecraft_resources import spacecraft_resource_trace
from planner.plugins.experiment.data_transport.routes import configure_delivery_routes
from planner.plugins.parameter_passports import attach_passport


def routed_case(
    *,
    mode="independent",
    policy="proportional",
    destinations=("center", "center"),
    step=2.0,
    unknown_b=False,
    latency_b=3.0,
):
    plan = plan_with_clock(step)
    raw = deepcopy(plan.scenario.config["parameter_registry"])
    second = {**deepcopy(raw["parameters"][0]), "parameter_id": "latency-b", "value": latency_b}
    if unknown_b:
        second.update(value=None, source_kind="unknown", unknown_reason="transport duration not measured")
    raw["parameters"].append(second)
    intent = attach_passport(
        ExperimentIntent(name="routes", scenario=plan.scenario, goals=plan.goals),
        registry_product(ParameterRegistry.from_dict(raw)),
    )
    intent = configure_delivery_routes(
        intent,
        {
            "station-a": {"receiver_id": destinations[0], "latency_parameter": "latency"},
            "station-b": {"receiver_id": destinations[1], "latency_parameter": "latency-b"},
        },
        readout_policy=policy,
    )
    plan.scenario = intent.scenario
    first = plan.actions[-1]
    first.name = first.goal_id = "send-a"
    first.kind = "downlink_a"
    first.parameters.update(
        channel_ids=["a"],
        channel_rates_bps=[80.0],
        data_mode=mode,
        ground_links=[{"channel_id": "a", "station_id": "station-a"}],
    )
    if mode == "duplicate":
        first.parameters["data_stream_id"] = "copy"
    second = first.clone()
    second.name = second.goal_id = "send-b"
    second.kind = "downlink_b"
    second.parameters.update(channel_ids=["b"], ground_links=[{"channel_id": "b", "station_id": "station-b"}])
    plan.actions.append(second)
    return plan


def run(plan):
    errors, rows, state = spacecraft_resource_trace(plan)
    assert not errors
    return TwinRunResult(
        name="analytical-queues",
        schedule=plan,
        success=True,
        feedback=DynamicConstraintFeedback(name="none"),
        executed_actions=[plan.actions[0].clone()],
        final_state={"resources": state},
    ), rows


def test_parallel_shares_assemble_once_at_common_receiver_and_ignore_integration_grid():
    receipts = []
    for step in (2.0, 0.25):
        plan = routed_case(step=step)
        original = deepcopy(plan.to_dict())
        with patch.object(ParameterRegistry, "from_dict", wraps=ParameterRegistry.from_dict) as read:
            execution, rows = run(plan)
        read.assert_called_once_with(plan.scenario.config["parameter_registry"])
        assert plan.to_dict() == original
        assert sum(sum(row["sent_bytes"]) for row in rows) == 20.0
        assert sum(row["downlink_a_bytes"] for row in rows) == 10.0
        assert sum(row["downlink_b_bytes"] for row in rows) == 10.0
        state = execution.final_state["resources"]
        assert sum(state["storage_used_bytes"]) == 0.0
        assert {row["station_id"]: row["bytes"] for row in state["data_receiver_events"]} == {
            "station-a": 10.0,
            "station-b": 10.0,
        }
        assert delivered_intervals(execution, plan.actions[0], "GP2", receiver_id="center", as_of_s=5.5) == [
            [0.0, 1.0]
        ]
        receipt = delivery_receipt(execution, plan.actions[0], "GP2", receiver_id="center")
        assert receipt["status"] == "DELIVERED" and receipt["received_at_s"] == 6.0
        assert not receipt["time_is_upper_bound"]
        receipts.append(state["data_receiver_events"])
    assert receipts[0] == receipts[1]


def test_independent_receivers_do_not_each_get_the_whole_shared_product():
    plan = routed_case(destinations=("receiver-a", "receiver-b"))
    execution, _ = run(plan)
    for receiver in ("receiver-a", "receiver-b"):
        assert (
            delivery_receipt(execution, plan.actions[0], "GP2", receiver_id=receiver)["status"]
            == "NOT_DELIVERED"
        )
        assert delivered_intervals(execution, plan.actions[0], "GP2", receiver_id=receiver) == []
    assert delivery_receipt(execution, plan.actions[0], "GP2")["status"] == "UNKNOWN"


def test_duplicate_paths_preserve_unique_bytes_and_use_the_first_complete_copy():
    plan = routed_case(mode="duplicate")
    execution, rows = run(plan)
    assert sum(sum(row["sent_bytes"]) for row in rows) == 20.0
    assert sum(row["downlink_a_bytes"] + row["downlink_b_bytes"] for row in rows) == 40.0
    assert sum(row["bytes"] for row in execution.final_state["resources"]["data_receiver_events"]) == 40.0
    receipt = delivery_receipt(execution, plan.actions[0], "GP2")
    assert receipt["received_at_s"] == 5.0  # поздняя копия приходит только к 7 s
    assert delivered_intervals(execution, plan.actions[0], "GP2", as_of_s=5.0) == [[0.0, 2.0]]


def test_missing_distribution_is_unknown_even_when_channel_volumes_are_known():
    plan = routed_case(policy=None, step=0.25)
    execution, rows = run(plan)
    assert sum(row["downlink_a_bytes"] for row in rows) == 10.0
    assert sum(row["downlink_b_bytes"] for row in rows) == 10.0
    assert delivery_receipt(execution, plan.actions[0], "GP2")["status"] == "UNKNOWN"
    assert delivered_intervals(execution, plan.actions[0], "GP2") is None
    assert not receiver_history_complete(execution.final_state["resources"], "center")


def test_equal_route_clocks_confirm_common_receiver_without_inventing_station_allocation():
    plan = routed_case(policy=None, latency_b=1.0)
    execution, rows = run(plan)
    assert any(row["downlink_a_bytes"] is None for row in rows)
    (event,) = execution.final_state["resources"]["data_receiver_events"]
    assert event["station_id"] is None and event["routing_status"] == "UNKNOWN"
    assert event["coverage_status"] == "KNOWN" and event["bytes"] == 20.0
    assert delivery_receipt(execution, plan.actions[0], "GP2")["received_at_s"] == 4.0


def test_unknown_clock_does_not_become_zero_delay_or_a_late_verdict():
    plan = routed_case(unknown_b=True)
    execution, _ = run(plan)
    assert delivery_receipt(execution, plan.actions[0], "GP2")["status"] == "UNKNOWN"
    assert not receiver_history_complete(execution.final_state["resources"], "center")
    plan = routed_case(mode="duplicate", unknown_b=True)
    execution, _ = run(plan)
    receipt = delivery_receipt(execution, plan.actions[0], "GP2")
    assert receipt["status"] == "DELIVERED" and receipt["received_at_s"] == 5.0
    assert receipt["time_is_upper_bound"]
    assert delivery_receipt(execution, plan.actions[0], "GP2", as_of_s=4.0)["status"] == "UNKNOWN"
    assert delivery_receipt(execution, plan.actions[0], "GP2", as_of_s=5.0)["status"] == "DELIVERED"


def test_sequential_contacts_route_different_parts_without_any_parallel_policy():
    plan = routed_case(policy=None)
    plan.actions[1].duration_s = 1.0
    plan.actions[2].start_s, plan.actions[2].duration_s = 3.0, 1.0
    execution, _ = run(plan)
    receipt = delivery_receipt(execution, plan.actions[0], "GP2")
    assert receipt["status"] == "DELIVERED" and receipt["received_at_s"] == 7.0
    assert delivered_intervals(execution, plan.actions[0], "GP2", as_of_s=4.0) == [[0.0, 1.0]]
    assert delivery_receipt(execution, plan.actions[0], "GP2", as_of_s=6.0)["status"] == "LATE"


def test_separate_storage_stripes_both_have_to_arrive():
    plan = routed_case(policy=None)
    plan.actions[0].parameters["recording_streams"][0]["group_fractions"] = [
        0.5,
        0.5,
        0.0,
        0.0,
        0.0,
        0.0,
        0.0,
    ]
    plan.actions[2].parameters["group_fractions"] = [0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0]
    execution, _ = run(plan)
    assert delivery_receipt(execution, plan.actions[0], "GP2")["received_at_s"] == 6.0
    assert delivered_intervals(execution, plan.actions[0], "GP2", as_of_s=5.0) == []


def test_initial_bytes_are_addressed_but_never_turn_into_a_scientific_observation():
    plan = routed_case()
    plan.scenario.config["resources"]["storage"]["initial_used_bytes"][0] = 10.0
    execution, rows = run(plan)
    state = execution.final_state["resources"]
    assert sum(sum(row["sent_bytes"]) for row in rows) == 30.0
    assert sum(row["bytes"] for row in state["data_receiver_initial_events"]) == 10.0
    assert sum(row["bytes"] for row in state["data_receiver_events"]) == 20.0
    assert all(row["source_identity"] == "initial_unknown" for row in state["data_receiver_initial_events"])
    assert all("action_id" not in row for row in state["data_receiver_initial_events"])
    assert delivery_receipt(execution, plan.actions[0], "GP2")["received_at_s"] == 6.5
    assert not receiver_history_complete(state, "center")


def test_missing_station_keeps_allocated_volume_without_claiming_a_destination():
    plan = routed_case()
    plan.actions[2].parameters["ground_links"] = []
    execution, _ = run(plan)
    events = execution.final_state["resources"]["data_receiver_events"]
    assert sum(row["bytes"] for row in events) == 20.0
    assert sum(row["bytes"] for row in events if row["routing_status"] == "UNKNOWN") == 10.0
    assert delivery_receipt(execution, plan.actions[0], "GP2")["status"] == "UNKNOWN"


@pytest.mark.parametrize("mode,arrival", [("independent", 6.0), ("duplicate", 5.0)])
def test_packet_metrics_receive_one_complete_product_from_routed_fragments(mode, arrival):
    from tests.planner.spacecraft.test_packet_observation import infer, packet_plan

    from planner.domain import ObservationGoal

    plan = routed_case(mode=mode)
    plan.scenario.config["science"] = deepcopy(packet_plan().scenario.config["science"])
    plan.scenario.config["science"]["delivery"]["receiver_id"] = "center"
    action = plan.actions[0]
    action.parameters.update(
        produces_observations=True, information_streams={"GP2": "flux"}, delivery_deadline_s=5.0
    )
    plan.goals.add(
        ObservationGoal(
            name=action.goal_id,
            target_id=action.target_id,
            kind=action.kind,
            duration_s=action.duration_s,
            parameters=deepcopy(action.parameters),
        )
    )
    data, result = infer(plan)
    assert data.arrays["receipt_history_complete"]
    assert len(data.records) == 1 and data.records[0]["received_at_s"] == arrival
    assert result.metrics["unique_delivered_bytes"] == 20.0
    assert result.metrics["mean_delivery_latency_s"] == arrival - 2.0


def test_monitoring_does_not_report_an_arrival_bound_as_exact_detection_delay():
    from tests.planner.spacecraft.test_packet_observation import resource_execution
    from tests.planner.spacecraft.test_solar_observation import solar_plan

    from planner.domain import ObservationGoal
    from planner.plugins.science.spacecraft.solar_events import SolarEventScienceEngine
    from planner.plugins.science.spacecraft.solar_observation import SolarObservationEngine

    plan = routed_case(mode="duplicate", unknown_b=True)
    plan.scenario.config["science"] = deepcopy(solar_plan().scenario.config["science"])
    model = plan.scenario.config["science"]["solar"]["source_model"]
    model.update(band="GP2", receiver_id="center")
    action = plan.actions[0]
    action.parameters["produces_observations"] = True
    plan.goals.add(
        ObservationGoal(
            name=action.goal_id,
            target_id=action.target_id,
            kind=action.kind,
            duration_s=action.duration_s,
            parameters=deepcopy(action.parameters),
        )
    )
    data = SolarObservationEngine().generate(resource_execution(plan))
    result = SolarEventScienceEngine().infer(data)
    assert data.records[0]["signal"] == 6.0
    assert data.records[0]["delivery_status"] == "UNKNOWN" and data.records[0]["received_at_s"] is None
    assert data.provenance["measurement_diagnostics"][0]["known_received_by_s"] == 5.0
    assert result.metrics["science_detectable_fraction"] == 1.0
    assert result.metrics["mean_first_delivered_detection_delay_s"] is None


@pytest.mark.parametrize("policy", ["guess", False, 1])
def test_unknown_allocation_policy_is_not_ignored(policy):
    from planner.errors import PlannerError

    with pytest.raises(PlannerError, match="STORAGE_READOUT_POLICY_INVALID"):
        routed_case(policy=policy)
