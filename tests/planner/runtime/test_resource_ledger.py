"""W03: аналитические балансы и потоковый интерфейс на малых ресурсных задачах."""

import json
from copy import deepcopy

import pytest
from tests.planner.spacecraft.test_spacecraft_resource_contracts import schedule

from planner.domain import Action, ExperimentIntent
from planner.errors import PlannerError
from planner.plugins.parameters import ParameterRecord, ParameterRegistry, registry_product
from planner.plugins.twin.spacecraft.equipment.ledger import SpacecraftResourceLedger
from planner.plugins.twin.spacecraft.spacecraft_resources import spacecraft_resource_trace
from planner.plugins.twin.spacecraft.spacecraft_thermal import thermal_interval
from planner.plugins.parameter_passports import attach_passport


def thermal(**changes):
    return {"initial_temperature_k": 300., "min_temperature_k": 200., "max_temperature_k": 330.,
            "heat_capacity_j_k": 100., "emissivity": 0., "radiator_area_m2": 0., "sink_temperature_k": 3.,
            "electrical_heat_fraction": 0., "external_heat_w": 10., "tolerance_k": 1e-9,
            "max_step_s": 1., **changes}


def plan_with_thermal(**changes):
    plan = schedule()
    plan.snapshot.config["resources"]["thermal"] = thermal(**changes)
    plan.snapshot.config["resources"]["storage"]["fifo_tracking"] = True
    return plan


@pytest.mark.parametrize("start,heat,limit,expected", [
    (300., 10., 300.25, (2.5, 6.)), (301., -20., 300.5, (0., 2.5)),
])
def test_thermal_exit_and_reentry_are_not_only_endpoint_checks(start, heat, limit, expected):
    values = thermal(initial_temperature_k=start, external_heat_w=heat, max_temperature_k=limit)
    result = thermal_interval(start, heat, values, 6.)
    assert result["temperature_k"] == pytest.approx(start + heat / 100 * 6)
    assert len(result["violations"]) == 1
    interval = result["violations"][0]
    assert (interval["start_offset_s"], interval["end_offset_s"]) == pytest.approx(expected)
    assert result["crossings"][0]["time_offset_s"] == pytest.approx(2.5)


def test_radiative_event_uses_original_nonlinear_model():
    values = thermal(initial_temperature_k=330., max_temperature_k=329., emissivity=.8,
                     radiator_area_m2=2., heat_capacity_j_k=1000., max_step_s=.5)
    result = thermal_interval(330., 0., values, 6.)
    crossing = result["crossings"][0]
    low, high = crossing["time_bracket_s"]
    assert high - low <= 1e-6 and crossing["method"] == "existing_rk4_bisection"
    from planner.plugins.twin.spacecraft import _resource_core
    middle = _resource_core.thermal_step(330., 0., 1000., .8, 2., 3., crossing["time_offset_s"], 1e-9, .5)
    assert middle == pytest.approx(329., abs=1e-6)
    assert result["violations"][0]["start_offset_s"] == 0.
    assert result["violations"][0]["end_offset_s"] == high


def test_streaming_and_retained_pass_have_same_physics_and_do_not_mutate_input():
    plan = plan_with_thermal(max_temperature_k=300.25)
    before = deepcopy(plan.to_dict())
    violations, rows, state = spacecraft_resource_trace(plan)
    emitted = []
    report = SpacecraftResourceLedger().evaluate(plan, sample_sink=emitted.append)
    assert emitted == rows and plan.to_dict() == before
    assert report["status"] == "INVALID" and len(report["violations"]) == len(violations)
    assert report["summary"]["samples"] == len(rows) == 3 and report["summary"]["retained_samples"] == 0
    assert report["final_state"]["temperature_k"] == state["temperature_k"]
    assert [v["time_range"] for v in report["violations"]] == [v.time_range for v in violations]
    assert next(v for v in report["violations"] if v["code"] == "1496_TEMPERATURE_LIMIT")["time_range"][0] == pytest.approx(2.5)
    assert rows[1]["thermal_limit_crossings"][0]["time_s"] == pytest.approx(2.5)


def test_crossing_on_shared_step_boundary_is_published_once():
    plan = plan_with_thermal(max_temperature_k=300.2)
    _, rows, _ = spacecraft_resource_trace(plan)
    events = [event for row in rows for event in row.get("thermal_limit_crossings", [])]
    assert len(events) == 1 and events[0]["time_s"] == pytest.approx(2.)


@pytest.mark.parametrize("surplus,initial", [(True, 60.), (True, 70.), (False, 60.)])
def test_full_energy_ledger_includes_efficiencies_and_curtailment(surplus, initial):
    plan = plan_with_thermal()
    resources = plan.snapshot.config["resources"]
    resources["battery"].update(initial_charge_ah=initial, charge_efficiency=.9, discharge_efficiency=.8)
    resources["solar_generation_w"][0]["value"] = 56. if surplus else 0.
    resources["base_power_w"][0]["value"] = 28.
    result = SpacecraftResourceLedger().evaluate(plan)
    assert result["status"] == "VALID"
    expected_change = (0. if initial == 70 else 28. * 6 * .9) if surplus else -28. * 6 / .8
    assert result["summary"]["stored_energy_change_j"] == pytest.approx(expected_change, abs=1e-7)
    assert result["summary"]["energy_balance_residual_j"] == pytest.approx(0., abs=1e-7)
    assert result["summary"]["curtailed_energy_j"] == pytest.approx(168. if initial == 70 else 0.)
    assert result["summary"]["conservation_checks"]["energy"]["passed"]


def test_independent_conservation_check_rejects_inconsistent_step_output(monkeypatch):
    from planner.plugins.twin.spacecraft.equipment import ledger as spacecraft_ledger
    actual = spacecraft_ledger.resource_trace
    def corrupted(*args, **kwargs):
        violations, trace, final = actual(*args, **kwargs)
        final["storage_used_bytes"][0] += 1000.
        return violations, trace, final
    monkeypatch.setattr(spacecraft_ledger, "resource_trace", corrupted)
    report = SpacecraftResourceLedger().evaluate(plan_with_thermal())
    assert report["status"] == "INVALID"
    assert not report["summary"]["conservation_checks"]["storage"]["passed"]
    assert report["violations"][-1]["code"] == "1798_STORAGE_CONSERVATION"


def test_unknown_thermal_and_fifo_coverage_do_not_become_valid():
    plan = schedule()
    result = SpacecraftResourceLedger(required_coverage=("thermal", "data_lineage")).evaluate(plan)
    assert result["status"] == "UNKNOWN"
    assert result["final_state"]["temperature_k"] is None and result["coverage"]["data_lineage"] == "not_modeled"


def test_missing_native_fuel_trace_is_unknown_not_physical_failure():
    plan = plan_with_thermal()
    initial = plan.snapshot.config["resources"]["initial_propellant_kg"]
    plan.snapshot.config["soap_payload"]["control_systems"] = {
        "pulse_engines": {"count": 1, "parameters": [{"propellant_mass_kg": initial}]}}
    result = SpacecraftResourceLedger().evaluate(plan)
    assert result["status"] == "UNKNOWN" and result["final_state"]["propellant_kg"] is None
    assert result["summary"]["violation_severity_counts"]["unknown"] == 1
    assert result["summary"]["violation_severity_counts"]["hard"] == 0
    assert result["units"]["final_state.propellant_kg"] == "kg"
    assert result["units"]["summary.unique_delivered_bytes"] == "byte"


def test_violation_output_is_bounded_but_count_and_sink_are_complete():
    plan = plan_with_thermal()
    resources = plan.snapshot.config["resources"]
    resources["battery"].update(initial_charge_ah=5., critical_ah=1., reserve_ah=10.)
    resources["solar_generation_w"][0]["value"] = 280.
    resources["integration_step_s"] = .01
    delivered = []
    result = SpacecraftResourceLedger(max_violation_records=5).evaluate(
        plan, violation_sink=lambda row: delivered.append(row["name"]))
    assert result["status"] == "INVALID" and len(result["violations"]) == 5
    assert result["summary"]["samples"] == 600
    assert result["summary"]["violation_records"] == len(delivered) == 601
    assert result["summary"]["violations_truncated"] and result["summary"]["retained_samples"] == 0


def test_battery_limits_use_actual_crossing_and_preserve_negative_proposal():
    plan = plan_with_thermal()
    resources = plan.snapshot.config["resources"]
    resources["battery"].update(initial_charge_ah=.5, critical_ah=0., reserve_ah=.25)
    resources["solar_generation_w"][0]["value"] = 0.
    resources["base_power_w"][0]["value"] = 28. * 3600.
    result = SpacecraftResourceLedger().evaluate(plan)
    reserve = next(v for v in result["violations"] if v["code"] == "0118_BATTERY_RESERVE")
    critical = next(v for v in result["violations"] if v["code"] == "0116_BATTERY_CRITICAL")
    assert reserve["time_range"][0] == pytest.approx(.25)
    assert critical["time_range"][0] == pytest.approx(.5)
    assert result["final_state"]["battery_charge_ah"] == pytest.approx(-5.5)
    assert result["status"] == "INVALID"


def test_capacity_above_legacy_bound_requires_explicit_configuration_passport():
    plan = plan_with_thermal()
    plan.snapshot.config["resources"]["battery"]["capacity_ah"] = 100.
    with pytest.raises(PlannerError, match="BATTERY_INVALID"):
        spacecraft_resource_trace(plan)
    record = ParameterRecord(parameter_id="battery.capacity", label="Заданный модельный заряд", quantity="charge",
        unit="A h", value=100., parameter_bounds=(80., 120.), source_kind="synthetic", calibration_status="not_calibrated",
        coverage=("large-model",), model_assumptions=("Модельная ёмкость для проверки масштабирования",),
        source_url_or_ref='tests/planner/runtime/test_resource_ledger.py', retrieval_date="2026-10-27")
    product = registry_product(ParameterRegistry("large-model", "large-model", 1, (record,)))
    intent = ExperimentIntent(name="source", snapshot=plan.snapshot.clone(), goals=plan.goals.clone())
    plan.snapshot = attach_passport(intent, product).snapshot
    result = SpacecraftResourceLedger().evaluate(plan)
    assert result["status"] == "VALID" and result["final_state"]["battery_charge_ah"] > 60.
    assert plan.snapshot.config["resources"]["battery"]["capacity_ah"] == 100.


def test_sink_cannot_modify_integrator_state_and_cancellation_propagates():
    plan = plan_with_thermal()
    def changed(row):
        row["battery_charge_ah"] = -999.
        row["storage_used_bytes"][0] = -999.
    result = SpacecraftResourceLedger().evaluate(plan, sample_sink=changed)
    assert result["final_state"]["battery_charge_ah"] > 60.
    assert result["final_state"]["storage_used_bytes"][0] == 0.
    calls = []
    def check():
        calls.append(1)
        if len(calls) == 2:
            raise PlannerError("0196_CANCELLED", "fixture cancellation")
    with pytest.raises(PlannerError, match="CANCELLED"):
        SpacecraftResourceLedger().evaluate(plan, control_check=check)
    assert len(calls) == 2


@pytest.mark.parametrize("mode,unique_rate", [("independent", 150e6), ("duplicate", 75e6)])
def test_unique_data_balance_at_two_600_mbit_links(mode, unique_rate):
    plan = plan_with_thermal()
    config = plan.snapshot.config["resources"]
    config["storage"]["initial_used_bytes"][0] = 2e9
    routing = [1., 0., 0., 0., 0., 0., 0.]
    plan.actions = [Action(name="send", goal_id="send", kind="downlink", target_id="ground", start_s=0., duration_s=6.,
        parameters={"channel_rates_bps": [600e6, 600e6], "data_mode": mode, "group_fractions": routing,
                    "additional_power_w": 0.})]
    result = SpacecraftResourceLedger().evaluate(plan)
    assert result["summary"]["unique_delivered_bytes"] == pytest.approx(6 * unique_rate)
    assert result["summary"]["storage_balance_residual_bytes"] == pytest.approx(0., abs=1e-6)
    assert result["final_state"]["storage_used_bytes"][0] == pytest.approx(2e9 - 6 * unique_rate)


def test_unknown_action_power_does_not_become_zero_consumption():
    plan = plan_with_thermal()
    plan.actions = [Action(name="unknown-load", goal_id="unknown-load", kind="hold", target_id="", start_s=0., duration_s=1.)]
    received = []
    result = SpacecraftResourceLedger().evaluate(plan, sample_sink=received.append)
    assert result["status"] == "UNKNOWN" and result["final_state"] == {} and not received
    assert result["summary"]["missing_action_power"] == ["unknown-load"]


def test_long_horizon_does_not_allocate_regular_grid_before_cancellation():
    plan = schedule()
    plan.snapshot.horizon_s = 1e9
    resources = plan.snapshot.config["resources"]
    resources["integration_step_s"] = 1.
    for key in ("solar_generation_w", "base_power_w"):
        resources[key][0]["end_s"] = 1e9
    received = []
    def stop():
        if len(received) == 3:
            raise PlannerError("0196_CANCELLED", "Only three scalar steps are permitted in this test")
    with pytest.raises(PlannerError, match="CANCELLED"):
        SpacecraftResourceLedger().evaluate(plan, sample_sink=lambda row: received.append(row["time_s"]), control_check=stop)
    assert received == [1., 2., 3.]


def test_registered_task_publishes_streams_and_keeps_input_without_soap(tmp_path, monkeypatch):
    from planner import MissionPlanner
    from planner.plugins.twin.spacecraft.soap_twin import SoapTwin
    from planner.storage.local_project_store import ProjectStore
    def forbidden(*args, **kwargs):
        pytest.fail("Resource-only task must not invoke native SOAP")
    monkeypatch.setattr(SoapTwin, "simulate_nominal", forbidden)
    store = ProjectStore(tmp_path)
    planner = MissionPlanner(store.create("ledger"), artifact_store=store)
    plan = plan_with_thermal(max_temperature_k=300.25)
    plan.snapshot.profile.twin = "soap"
    planner.project.add_item(plan)
    before = plan.to_dict()
    result = planner.run_task(plan, task="evaluate_resource_ledger", configuration={"max_violation_records": 1})
    assert result.data["status"] == "INVALID" and plan.to_dict() == before
    assert len(result.data["violations"]) == 1 and result.data["summary"]["violations_truncated"]
    samples = [json.loads(line) for line in store.read_artifact("ledger", result.artifacts["samples"]).splitlines()]
    violations = [json.loads(line) for line in store.read_artifact("ledger", result.artifacts["violations"]).splitlines()]
    assert len(samples) == 3 and len(violations) == result.data["summary"]["violation_records"]
    store.save(planner.project.name, planner.project)
    assert store.open("ledger").get_item(result.name).artifacts["samples"].sha256 == result.artifacts["samples"].sha256
    assert not list((store.project_path("ledger") / "tmp").glob("resource-ledger-*"))


def test_generic_ledger_task_accepts_unrelated_instrument_without_spacecraft_resources(tmp_path, monkeypatch):
    from planner.runtime.extensions import ApplicationPlugin
    from planner import MissionPlanner
    from planner.runtime.registry import engine_spec
    from planner.domain import EngineProfile, Goals, ModelSnapshot, ScheduleCandidate
    from planner.plugins.twin.ledger_task import EvaluateResourceLedger
    from planner.plugins.twin.resource_ledger import ledger_report
    from planner.storage.local_project_store import ProjectStore

    class Laboratory:
        DOMAINS = ("laboratory",)
        def __init__(self):
            self.spec = engine_spec(type(self), "twin", "laboratory")
        def resource_ledger(self, **options):
            assert not options
            return self
        def evaluate(self, plan, *, sample_sink, violation_sink, control_check):
            control_check()
            sample_sink({"time_s": 1., "dose": .5})
            return ledger_report("VALID", {"dose": .5}, {"samples": 1}, {"dose": "modeled"}, {"dose": "Gy"}, [])
    def register(registry, **kwargs):
        registry.register(Laboratory())
    store = ProjectStore(tmp_path)
    plugin = ApplicationPlugin(name="laboratory", register_engines=register, tasks=(EvaluateResourceLedger,))
    checks = []
    planner = MissionPlanner(store.create("laboratory"), artifact_store=store, plugins=(plugin,),
                             control=lambda: checks.append("checked"))
    scene = ModelSnapshot(name="lab", domain="laboratory", epoch_utc="2026-01-01T00:00:00Z",
        horizon_s=1., time_quantum_s=1., profile=EngineProfile(name="lab", twin="laboratory"))
    plan = ScheduleCandidate(name="lab", snapshot=scene, goals=Goals(name="empty"))
    result = planner.run_task(plan, task="evaluate_resource_ledger")
    assert result.data["final_state"] == {"dose": .5} and result.data["units"] == {"dose": "Gy"}
    assert len(checks) >= 2  # During the model step and before CAS publication.
    for damage in ({"status": "UNEXPECTED"}, {"final_state": {"dose": float("inf")}}, {"summary": []}):
        monkeypatch.setattr(Laboratory, "evaluate", lambda self, plan, **kwargs: result.data | damage)
        failure = planner.run_task(plan, task="evaluate_resource_ledger", raise_on_error=False)
        assert not failure["status"] and "1032_RESOURCE_LEDGER_INVALID" in failure["error"]


def test_ledger_validates_passport_and_subsystems_once():
    from unittest.mock import patch
    from planner.plugins.twin.spacecraft.equipment import battery
    from planner.plugins.twin.spacecraft.telemetry import passport
    from planner.plugins.twin.spacecraft import spacecraft_thermal
    with patch.object(passport, 'checked_passport', wraps=passport.checked_passport) as registry, \
         patch.object(battery, 'validate_battery', wraps=battery.validate_battery) as energy, \
         patch.object(spacecraft_thermal, 'validate_thermal', wraps=spacecraft_thermal.validate_thermal) as heat:
        SpacecraftResourceLedger().evaluate(schedule())
    assert [registry.call_count, energy.call_count, heat.call_count] == [1, 1, 1]
