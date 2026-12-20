"""Контакт ограничивает поток, но не создаёт данные или физическую задержку."""

from copy import deepcopy

import pytest

from tests.planner.data_transport.reception_cases import reception_case
from planner.errors import PlannerError
from planner.plugins.twin.spacecraft.equipment.ledger import SpacecraftResourceLedger
from planner.plugins.twin.spacecraft.spacecraft_resources import spacecraft_resource_trace
from planner.plugins.experiment.data_transport.reception import receiver_admission


def test_contact_edges_preserve_storage_and_fifo_at_any_integration_step():
    results = []
    for step in (2.0, 0.25):
        plan, admission, _, _ = reception_case(step=step)
        original = deepcopy(plan.to_dict())
        errors, trace, state = spacecraft_resource_trace(plan, receiver_admissions={"a": admission})
        assert not errors
        assert plan.to_dict() == original
        assert sum(state["storage_used_bytes"]) == pytest.approx(10.0)
        assert sum(sum(row["sent_bytes"]) for row in trace) == pytest.approx(10.0)
        assert all(row["start_s"] >= 3.0 and row["time_s"] <= 3.5 for row in trace if sum(row["sent_bytes"]))
        assert any(
            row["downlink_states"][0]["channels"][0]["reason"] == "receiver_not_admitted"
            for row in trace
            if row["downlink_states"]
        )
        events = state["data_delivery_events"]
        assert events[0]["sent_start_s"] == 3.0 and events[0]["sent_end_s"] == 3.5
        assert events[0]["received_end_s"] == 4.5  # явно заданные часы доставки +1 s
        results.append(events)
    assert results[0] == results[1]


@pytest.mark.parametrize("stop,remaining", [(4., 10.), (3.25, 15.)])
def test_abort_preserves_admitted_transfer(stop, remaining):
    from planner.domain import DynamicConstraintFeedback, TwinRunResult
    from planner.plugins.twin.spacecraft.telemetry.routine_monitor import monitor_spacecraft
    from tests.planner.runtime.test_routine_conditions import rule

    plan, admission, _, _ = reception_case(abort=rule(f"elapsed >= {stop - 2}"))
    native = [{"table": "telemetry", "time_s": t} for t in (2., 3., stop)]
    _, rows, final = spacecraft_resource_trace(plan, native_telemetry=native, receiver_admissions={"a": admission})
    result = TwinRunResult(name="forecast", schedule=plan.clone(), success=True, telemetry=[*native, *rows],
        feedback=DynamicConstraintFeedback(name="feedback", resource_profiles=rows), final_state={"resources": final})
    cut = monitor_spacecraft(plan, result).final_state
    assert cut["time_s"] == stop
    assert sum(cut["resources"]["storage_used_bytes"]) == remaining
    assert sum(row["bytes"] for row in cut["resources"]["data_delivery_events"]) == 20. - remaining


def test_missing_delivery_clock_remains_unknown_after_admission():
    plan, admission, ground, orbit = reception_case()
    del plan.snapshot.config["resources"]["storage"]["delivery_clock"]
    plan.snapshot.config["resources"]["storage"]["fifo_tracking"] = True
    # Изменение физических входов требует нового свидетельства, даже если орбита та же.
    from planner.domain.plans import schedule_hash
    from planner.physics.spacecraft.trajectory import SampledTrajectory
    from planner.plugins.twin.antenna.antennaarray import AntennaTwin

    orbit = SampledTrajectory(**(orbit.to_dict() | {"provenance": {"schedule_hash": schedule_hash(plan)}}))
    ground = AntennaTwin().with_inputs({"spacecraft": orbit}).simulate_nominal(ground.schedule)
    admission = receiver_admission(
        "permission",
        ground,
        orbit,
        target_id="spacecraft",
        station_id="a",
        capacity_bps=160.0,
        capacity_source="synthetic",
    )
    _, _, state = spacecraft_resource_trace(plan, receiver_admissions={"a": admission})
    assert state["data_delivery_clock"]["status"] == "UNKNOWN"
    assert state["data_delivery_events"][0]["received_end_s"] is None


def test_declared_capacity_cannot_be_silently_lowered():
    plan, admission, _, _ = reception_case(capacity=80.0)
    errors, trace, state = spacecraft_resource_trace(plan, receiver_admissions={"a": admission})
    assert {v.code for v in errors} == {"0968_RECEIVER_CAPACITY_EXCEEDED"}
    assert sum(state["storage_used_bytes"]) == 20.0
    assert sum(sum(row["sent_bytes"]) for row in trace) == 0.0
    report = SpacecraftResourceLedger(required_coverage=("storage", "downlink")).evaluate(
        plan, receiver_admissions={"a": admission}
    )
    assert report["status"] == "INVALID"


def test_geometry_failure_retains_precedence_and_does_not_empty_buffer():
    plan, admission, _, _ = reception_case()
    _, trace, state = spacecraft_resource_trace(
        plan, receiver_admissions={"a": admission}, failed_downlinks=["send"]
    )
    assert sum(state["storage_used_bytes"]) == 20.0
    assert all(
        row["downlink_states"][0]["channels"][0]["reason"] == "geometry_unconfirmed"
        for row in trace
        if row["downlink_states"]
    )


def test_receiver_capacity_applies_to_sum_of_channels():
    plan, admission, _, _ = reception_case(channels=("a", "b"))
    errors, _, state = spacecraft_resource_trace(plan, receiver_admissions={"a": admission})
    assert errors[0].code == "0968_RECEIVER_CAPACITY_EXCEEDED"
    assert errors[0].observed["rate_bps"] == 320.0
    assert sum(state["storage_used_bytes"]) == 20.0


def test_known_absence_of_contact_is_different_from_missing_admission():
    plan, admission, _, _ = reception_case(receiver_id="b")
    assert admission.data["intervals_s"] == []
    errors, _, state = spacecraft_resource_trace(plan, receiver_admissions={"b": admission})
    assert not errors and sum(state["storage_used_bytes"]) == 20.0


def test_binding_soap_preserves_registry_instance_and_rejects_stale_plan_before_native():
    from planner.domain.plans import schedule_hash
    from planner.plugins.twin.spacecraft.soap_twin import SoapTwin

    plan, admission, _, _ = reception_case()

    class NoNative:
        def run_sequence(self, *args, **kwargs):
            pytest.fail("Чужой допуск должен быть отвергнут до native")

    twin = SoapTwin(simulator=NoNative())
    bound = twin.with_inputs({"a": admission})
    assert bound is not twin and twin.receiver_admissions is None
    admission.data["capacity_bps"] = 1.0
    assert bound.receiver_admissions["a"].data["capacity_bps"] == 160.0
    plan.actions[-1].duration_s -= 0.5
    plan.status, plan.checked_hash = "FEASIBLE", schedule_hash(plan)
    with pytest.raises(PlannerError, match="RECEIVER_PLAN_MISMATCH"):
        bound.simulate_nominal(plan)


@pytest.mark.parametrize(
    "change,code",
    [
        ("plan", "0977_RECEIVER_PLAN_MISMATCH"),
        ("missing", "0966_RECEIVER_ADMISSION_MISSING"),
        ("identity", "0981_RECEIVER_STATION_MISMATCH"),
        ("altered", "0964_RECEIVER_ADMISSION_CHANGED"),
    ],
)
def test_unrelated_or_modified_receipts_are_rejected(change, code):
    plan, admission, _, _ = reception_case()
    inputs = {"a": admission}
    if change == "plan":
        plan.actions[-1].duration_s -= 0.5
    elif change == "missing":
        inputs = {}
    elif change == "identity":
        inputs = {"other": admission}
    else:
        admission.data["intervals_s"] = [[0.0, 6.0]]
    with pytest.raises(PlannerError, match=code):
        spacecraft_resource_trace(plan, receiver_admissions=inputs)


@pytest.mark.parametrize("change", ["failed", "shortened", "wrong_target", "wrong_trajectory"])
def test_only_exact_confirmed_ground_execution_can_authorize_flow(change):
    _, _, ground, orbit = reception_case()
    target = "spacecraft"
    if change == "failed":
        ground.success = False
    elif change == "shortened":
        ground.executed_actions[0].duration_s /= 2
    elif change == "wrong_target":
        target = "unrelated"
    else:
        from planner.physics.spacecraft.trajectory import SampledTrajectory

        raw = orbit.to_dict()
        raw["positions_m"][0][0] += 1.0
        orbit = SampledTrajectory(**raw)
    with pytest.raises(PlannerError, match="RECEIVER_"):
        receiver_admission(
            "bad",
            ground,
            orbit,
            target_id=target,
            station_id="a",
            capacity_bps=160.0,
            capacity_source="synthetic",
        )


def test_ledger_preserves_power_commands_and_conservation():
    plan, admission, _, _ = reception_case()
    ledger = SpacecraftResourceLedger(required_coverage=("storage", "downlink"))
    reference = ledger.evaluate(plan)
    result = ledger.evaluate(plan, receiver_admissions={"a": admission})
    assert result["status"] == "VALID"
    assert result["summary"]["load_energy_j"] == reference["summary"]["load_energy_j"]
    assert result["summary"]["unique_delivered_bytes"] == 10.0
    assert result["summary"]["storage_balance_residual_bytes"] == 0.0


def test_admission_requires_a_confirmed_beam_even_for_an_earlier_execution():
    _, _, ground, orbit = reception_case()
    for row in ground.telemetry:
        row.pop('receiver_beam_margin_deg', None)
    with pytest.raises(PlannerError, match='RECEIVER_EXECUTION_REQUIRED'):
        receiver_admission('permission', ground, orbit, target_id='spacecraft', station_id='a',
                           capacity_bps=160., capacity_source='test')


def test_orbital_pass_does_not_spend_unconfirmed_bytes():
    from runpy import run_path
    planner, results = run_path('tutorials/spacecraft/13_receiver_admission.py')['run_example']()
    with planner:
        first = results['preliminary']
        assert first.success and sum(first.final_state['resources']['storage_used_bytes']) == 750.
        assert not any(sum(row['sent_bytes']) for row in first.telemetry if 'sent_bytes' in row)
        assert results['sent_bytes'] == 200. and results['stored_bytes'] == 550.
