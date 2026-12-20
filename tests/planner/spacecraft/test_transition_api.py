"""W02: literal L3 outcomes и малые GDS-планы; это не native научная приёмка."""

import json
from copy import deepcopy
from datetime import datetime, timedelta
from types import SimpleNamespace

import gds
import pytest
from jsonschema import Draft202012Validator
from tests.planner.spacecraft.test_spacecraft_scheduler import ReplayFixture
from tests.planner.spacecraft.test_spacecraft_scheduler import intent

from planner import MissionPlanner
from planner.runtime.registry import default_registry, engine_spec
from planner.domain.simulation import SimulatorResultEnvelope
from planner.domain import Action, Goals, ObservationGoal, ScheduleCandidate, TimeWindow, Violation
from planner.domain.plans import schedule_hash
from planner.errors import PlannerError
from planner.plugins.scheduler.checker import check_schedule
from planner.plugins.scheduler.spacecraft.dynamics.callbacks import SpacecraftCallbacks
from planner.plugins.scheduler.spacecraft.spacecraft_transition_api import RESULT_FORMAT
from planner.plugins.scheduler.spacecraft.spacecraft_transition_api import check_transition
from planner.plugins.scheduler.spacecraft.spacecraft_transition_api import transition_request
from planner.plugins.scheduler.spacecraft.spacecraft_transition_api import transition_schema
from planner.plugins.twin.spacecraft.telemetry.transition import action_duration_feedback
from planner.storage.local_project_store import ProjectStore, file_digest


def source():
    value = intent()
    value.snapshot.config["wheel_momentum_limits_nms"] = [10.] * 4
    value.snapshot.config["soap_payload"]["control_systems"] = {
        "reaction_wheels": {"count": 4, "parameters": [{"inertia": [1., 1., 1.], "initial_speed": [0.] * 4}]}}
    value.snapshot.config["resources"] = {"battery": {"initial_charge_ah": 60.},
        "thermal": {"initial_temperature_k": 300.}, "storage": {"initial_used_bytes": [0., 0.]},
        "initial_propellant_kg": 5.}
    return value


@pytest.mark.parametrize('requested,reported,code', [
    (9.99999, 5., None),  # Реальный OutputInfo короткого slew на 10 s.
    (10., 10.00003, None),
    (9.99, 5., '1217_SOAP_DURATION_OUTPUT_INVALID'),
    (10., 10.01, '1211_SLEW_DURATION_TOO_SHORT'),
])
def test_native_duration_uses_declared_roundoff_without_changing_raw_values(tmp_path, requested, reported, code):
    value = source()
    action = Action(name='slew', goal_id='slew', kind='slew', target_id='', start_s=0., duration_s=10.,
                    parameters={'soap': {'kind': 'slew'}})
    plan = ScheduleCandidate(name='duration-binding', snapshot=value.snapshot, goals=Goals(name='empty'), actions=[action])
    path = tmp_path / 'native-outcomes.json'
    row = {'mode':'slew', 'start_time_utc':value.snapshot.epoch_utc, 'isObserved':True,
           'duration_s':requested, 'sd_time_s':reported}
    path.write_text(json.dumps({'schema_version':'soap-action-outcomes-1.0', 'records':[row]}))
    errors, hints, measurements = action_duration_feedback(plan, SimpleNamespace(native_artifacts={'action_outcomes':str(path)}))
    assert [e.code for e in errors] == ([] if code is None else [code])
    if code != '1217_SOAP_DURATION_OUTPUT_INVALID':
        assert measurements[0]['requested_duration_s'] == requested
        assert measurements[0]['native_reported_duration_s'] == reported
    assert hints == ({'slew':11.} if code == '1211_SLEW_DURATION_TOO_SHORT' else {})


class MeasuredFixture(ReplayFixture):
    """Заданные числа и реальные файлы receipt; ни один исполняемый файл не запускается."""

    DOMAINS = ("spacecraft", "svlbi")

    def __init__(self, root, *, status="SUCCESS", required=2., margin=9.):
        super().__init__()
        self.root, self.status, self.required, self.margin = root, status, required, margin
        self.binary = root / "literal-model-input"
        self.binary.write_bytes(b"synthetic fixture, not a simulator")
        self.spec = engine_spec(type(self), "twin", "soap")
        self.bad_quaternion = None
        self.with_evidence = True
        self.missing_trace = False

    def provenance_inputs(self):
        return {"source_kind": "synthetic", "fixture_file": file_digest(self.binary),
                "status": self.status, "required": self.required, "margin": self.margin,
                "bad_quaternion": self.bad_quaternion, "with_evidence": self.with_evidence,
                "missing_trace": self.missing_trace}

    def simulate_nominal(self, schedule, seed):
        result = super().simulate_nominal(schedule, seed)
        native_rows = []
        for action in schedule.actions:
            if action.parameters.get("soap", {}).get("kind") == "slew":
                epoch = datetime.fromisoformat(schedule.snapshot.epoch_utc)
                native_rows.append({"mode": "slew", "start_time_utc": (epoch + timedelta(seconds=action.start_s)).isoformat(),
                    "isObserved": True, "duration_s": action.duration_s, "sd_time_s": self.required})
        outcomes = self.root / f"outcomes-{len(self.calls)}.json"
        outcomes.write_text(json.dumps({"schema_version": "soap-action-outcomes-1.0", "records": native_rows}))
        errors, hints, measurements = action_duration_feedback(schedule, SimpleNamespace(native_artifacts={"action_outcomes": str(outcomes)}))
        result.feedback.violations.extend(errors)
        result.feedback.realized_durations = hints
        result.success = result.success and not errors and self.status == "SUCCESS"
        if self.missing_trace:
            result.success = False
            result.feedback.violations.append(Violation(name="missing", code="1230_SOAP_TRACE_INCOMPLETE", message="fixture"))
        if self.bad_quaternion is not None:
            result.final_state["quaternion_wxyz"] = self.bad_quaternion
        result.final_state["wheel_momenta_nms"] = [0.] * 4
        result.final_state["resources"] = {"battery_charge_ah": 60., "temperature_k": 300.,
                                            "storage_used_bytes": [0., 0.], "propellant_kg": 5.}
        result.telemetry = [{"time_s": schedule.snapshot.horizon_s, "memory_free_bytes": [20., 30.],
                             **{f"wheel_{i}_margin_nms": self.margin for i in range(1, 5)}}]
        result.telemetry_units = {"time_s": "s", "memory_free_bytes": "byte",
                                  **{f"wheel_{i}_margin_nms": "N m s" for i in range(1, 5)}}
        receipt = self.root / f"receipt-{len(self.calls)}.json"
        before = {"executable_sha256": file_digest(self.binary), "fixture_only": True}
        receipt.write_text(json.dumps({"before": before, "after": before, "inputs_unchanged": True}))
        native = {"ok": self.status == "SUCCESS", "status": self.status, "run_id": f"literal-{len(self.calls)}",
                  "issues": [], "artifacts": {"provenance": str(receipt)} if self.with_evidence else {}}
        result.provenance = {"source_kind": "synthetic", "native_action_durations": measurements,
                             "soap_result": SimulatorResultEnvelope.from_native(native, simulator="soap").to_dict()}
        return result


def request(value=None, **options):
    value = value or source()
    return transition_request(value, goal_id="obs-0", start_epoch=value.snapshot.epoch_utc,
                              requested_duration_s=options.pop("requested_duration_s", 2.), **options)


def test_json_transition_preserves_full_input_and_reports_measured_scope(tmp_path):
    model = MeasuredFixture(tmp_path)
    payload = request(required_momentum_margin={"value": 10., "unit": "%"})
    original = deepcopy(payload)
    report = check_transition(payload, twin=model)
    assert payload == original
    assert report["status"] == "VALID" and report["feasible"]
    assert report["requested_duration"] == report["realized_duration"] == report["duration_s"] == 2.
    assert report["margin"]["value"] == .9 and report["margin"]["required"] == .1
    assert report["dynamic_margins"]["memory_free_bytes[1]"]["value"] == 30.
    assert report["binary_hash"] == file_digest(model.binary)
    assert report["start_state"]["quaternion_wxyz"] == [1., 0., 0., 0.]
    assert report["end_state"]["quaternion_wxyz"] == [0., 1., 0., 0.]
    assert report["recheck_full_plan_required"] and report["required_auxiliary_actions"] == []
    assert report["twin_evaluations"] == 1
    Draft202012Validator(transition_schema(RESULT_FORMAT)).validate(report)


def test_evidence_keeps_native_receipt_without_serializing_the_entire_schedule(tmp_path):
    value = source()
    callbacks = SpacecraftCallbacks(value.snapshot, value.goals.get_items(), MeasuredFixture(tmp_path))
    result = callbacks.replay([(-1, 0., 2.)], 2., evidence=True)
    assert result["evidence"]["run_id"] == "literal-1"
    assert "schedule" not in result


def test_nonzero_time_replays_prefix_without_resetting_base_state(tmp_path):
    model, value = MeasuredFixture(tmp_path), source()
    prefix = ScheduleCandidate(name="empty-prefix", snapshot=value.snapshot.clone(), goals=Goals(name="empty"))
    payload = transition_request(value, goal_id="obs-0", start_epoch="2020-01-01T00:00:03Z",
        requested_duration_s=2., prefix=prefix, expected_start_state={"quaternion_wxyz": [1., 0., 0., 0.]})
    report = check_transition(payload, twin=model)
    assert report["status"] == "VALID" and report["prefix_ref"] == schedule_hash(prefix)
    assert [row.snapshot.horizon_s for row in model.calls] == [3., 5.]
    assert {row.snapshot.epoch_utc for row in model.calls} == {value.snapshot.epoch_utc}
    assert all(row.snapshot.config["soap_payload"] == value.snapshot.config["soap_payload"] for row in model.calls)
    assert model.calls[-1].actions[-1].start_s == 3.


@pytest.mark.parametrize("status", ["TIMEOUT", "CANCELLED", "FAILED", "INPUT_INVALID"])
def test_execution_failure_is_unknown_and_never_cached(tmp_path, status):
    model, value = MeasuredFixture(tmp_path, status=status), source()
    report = check_transition(request(value), twin=model)
    assert report["status"] == "UNKNOWN" and not report["feasible"]
    callback = SpacecraftCallbacks(value.snapshot, value.goals.get_items(), model)
    first = callback.replay([(-1, 0., 2.)], 2.)
    callback.replay([(-1, 0., 2.)], 2.)
    assert not callback.cache and callback.native_evaluations == 2
    expected = gds.DurationStatus.TIMEOUT if status == "TIMEOUT" else gds.DurationStatus.UNKNOWN
    assert callback.duration_status(first) == expected


def test_missing_trace_or_receipt_does_not_become_valid(tmp_path):
    model = MeasuredFixture(tmp_path)
    model.missing_trace = True
    assert check_transition(request(), twin=model)["status"] == "UNKNOWN"
    model.missing_trace = False; model.with_evidence = False
    report = check_transition(request(), twin=model)
    assert report["status"] == "UNKNOWN" and report["binary_hash"] is None
    model.with_evidence = True; model.bad_quaternion = [2., 0., 0., 0.]
    assert check_transition(request(), twin=model)["status"] == "UNKNOWN"


def test_measured_duration_and_each_rotor_margin_are_constraints(tmp_path):
    model = MeasuredFixture(tmp_path, required=3.1)
    report = check_transition(request(), twin=model)
    assert report["status"] == "INVALID" and report["realized_duration"] is None
    assert report["required_duration"] == 4.
    assert any(item["code"] == "1211_SLEW_DURATION_TOO_SHORT" for item in report["issues"])
    model.required = 2.; model.margin = .5
    report = check_transition(request(required_momentum_margin={"value": 1., "unit": "N m s"}), twin=model)
    assert report["status"] == "INVALID" and report["margin"]["per_wheel"] == [.5] * 4
    assert report["required_auxiliary_actions"] is None  # Не выдумывать непроверенную разгрузку.


def test_measured_duration_reaches_existing_gds_repair(tmp_path):
    from planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
    model, value = MeasuredFixture(tmp_path, required=3.1), source()
    parameters = {"soap": {"kind": "slew", "quaternion_wxyz": [0., 1., 0., 0.]},
                  "target_quaternion_wxyz": [0., 1., 0., 0.], "pointing_tolerance_rad": .01,
                  "pointing_at_end": True, "produces_observations": False}
    goals = Goals(name="manual")
    goals.add(ObservationGoal(name="manual-slew", kind="slew", target_id="s", duration_s=2.,
        resources=["spacecraft"], windows=[TimeWindow(name="window", start_s=0., end_s=10.)], parameters=parameters))
    action = Action(name="manual-slew", goal_id="manual-slew", kind="slew", target_id="s", start_s=0., duration_s=2.,
                    resources=["spacecraft"], parameters=parameters)
    candidate = check_schedule(ScheduleCandidate(name="manual", snapshot=value.snapshot, goals=goals, actions=[action]))
    execution = model.simulate_nominal(candidate, 42)
    assert not execution.success and execution.feedback.realized_durations == {"manual-slew": 4.}
    repaired = GdsScheduler(twin=model).repair(candidate, execution.feedback)
    assert repaired.status == "FEASIBLE"
    assert repaired.actions[0].duration_s == 4.
    assert candidate.actions[0].duration_s == 2.


def _check_fresh_cache(tmp_path, monkeypatch, *, bound):
    from soap_adapter.cache import CachedSoapSimulator
    from planner.plugins.twin.spacecraft.soap_twin import SoapTwin
    from soap_adapter.contracts import SimulationResult, SimulationStatus

    calls = []
    def run_sequence(*args, **kwargs):
        calls.append("fresh")
        return SimulationResult(ok=True, status=SimulationStatus.SUCCESS, run_id="literal")
    cache = CachedSoapSimulator(SimpleNamespace(run_sequence=run_sequence), tmp_path / "cache")
    outer = CachedSoapSimulator(cache, tmp_path / "outer") if bound else cache
    twin = SoapTwin(simulator=outer)
    original = twin.with_inputs({}) if bound else twin
    def simulate(self, schedule, seed):
        assert self is not original and self.simulator is not outer and not self.simulator.enabled
        return self.simulator.run_sequence({}, ())
    monkeypatch.setattr(SoapTwin, "simulate_nominal", simulate)
    assert original.recheck_full_plan(None).run_id == "literal"
    assert calls == ["fresh"] and original.simulator is outer
    assert outer.enabled and cache.enabled and outer.misses == cache.misses == 0
    native = SimulationResult(ok=True, status=SimulationStatus.SUCCESS, run_id="before-parser-failure")
    def failed_parse(self, schedule, seed):
        self.last_native_result = native
        raise ValueError("literal parser failure")
    monkeypatch.setattr(SoapTwin, "simulate_nominal", failed_parse)
    with pytest.raises(ValueError, match="literal parser failure"):
        original.recheck_full_plan(None)
    assert original.last_native_result is native and cache.enabled


def test_full_plan_bypasses_cache_owned_by_bound_twin(tmp_path, monkeypatch):
    _check_fresh_cache(tmp_path, monkeypatch, bound=True)


def test_full_plan_check_uses_fresh_hook_and_cache_flag_is_not_shared(tmp_path, monkeypatch):
    _check_fresh_cache(tmp_path, monkeypatch, bound=False)

    class FreshFixture(ReplayFixture):
        def recheck_full_plan(self, schedule, seed):
            self.full_calls = getattr(self, "full_calls", 0) + 1
            return self.simulate_nominal(schedule, seed)
    model = FreshFixture()
    from planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
    plan = GdsScheduler(twin=model).plan(intent())
    assert plan.status == "FEASIBLE" and model.full_calls >= 1


@pytest.mark.parametrize("mutation", ["epoch", "quaternion", "asset"])
def test_prefix_cache_detects_changed_model_before_reuse(tmp_path, mutation):
    model, value = MeasuredFixture(tmp_path), source()
    callback = SpacecraftCallbacks(value.snapshot, value.goals.get_items(), model)
    callback.replay([(-1, 0., 2.)], 2.)
    callback.replay([(-1, 0., 2.)], 2.)
    assert len(model.calls) == 1
    if mutation == "epoch": value.snapshot.epoch_utc = "2020-01-02T00:00:00Z"
    elif mutation == "quaternion": value.snapshot.config["soap_payload"]["spacecraft"]["quaternion"] = [0., 1., 0., 0.]
    else: model.binary.write_bytes(b"changed fixture bytes")
    with pytest.raises(PlannerError, match="PROVENANCE_INPUT_CHANGED"):
        callback.replay([(-1, 0., 2.)], 2.)
    assert not callback.cache and len(model.calls) == 1


@pytest.mark.parametrize("mutation", ["operation", "mode", "target", "unit", "prefix_hash", "unknown_state", "huge_duration"])
def test_malformed_request_is_rejected_before_l3(tmp_path, mutation):
    model, value = MeasuredFixture(tmp_path), source()
    payload = request(value)
    if mutation == "operation": payload["operation"] = "restore_native_checkpoint"
    elif mutation == "mode": payload["options"]["mode"] = "native_resume"
    elif mutation == "target": payload["action"]["target_quaternion"] = [2., 0., 0., 0.]
    elif mutation == "unit": payload["constraints"]["required_momentum_margin"] = {"value": 1., "unit": "kg"}
    elif mutation == "prefix_hash": payload["prefix_ref"] = "a" * 64
    elif mutation == "unknown_state": payload["state"]["time"] = "2020-01-01T00:00:03Z"
    else: payload["action"]["requested_duration_s"] = 10**400
    with pytest.raises(PlannerError):
        check_transition(payload, twin=model)
    assert not model.calls


def test_expected_state_is_an_assertion_not_a_replacement(tmp_path):
    model = MeasuredFixture(tmp_path)
    payload = request(expected_start_state={"quaternion_wxyz": [0., 1., 0., 0.]})
    result = check_transition(payload, twin=model)
    assert result["status"] == "UNKNOWN" and not model.calls
    assert result["issues"][0]["code"] == "1592_TRANSITION_STATE_MISMATCH"
    assert result["start_state"]["quaternion_wxyz"] == [1., 0., 0., 0.]


def test_msb_task_saves_json_result_and_reopens_without_new_msb_operation(tmp_path):
    model = MeasuredFixture(tmp_path)
    engines = default_registry(); engines.engines[("twin", "soap")] = model
    store = ProjectStore(tmp_path / "data")
    planner = MissionPlanner(store.create("transition"), registry=engines, artifact_store=store)
    value = source(); planner.project.add_item(value)
    result = planner.run_task(value, task="check_spacecraft_transition", goal_id="obs-0",
        start_epoch=value.snapshot.epoch_utc, requested_duration_s=2.)
    assert result.format_id == RESULT_FORMAT and result.data["status"] == "VALID"
    assert "check_spacecraft_transition" not in planner.describe_operations()
    store.save(planner.project.name, planner.project)
    assert store.open(planner.project.name).get_item(result.name).data == result.data


def test_native_duration_is_measured_before_rounding_to_execution_slots(tmp_path):
    import gds

    value = source()
    del value.snapshot.config["transition"]["duration_grid_s"]
    twin = MeasuredFixture(tmp_path, required=2.2)
    callbacks = SpacecraftCallbacks(value.snapshot, value.goals.get_items(), twin)
    result = callbacks.transition(SimpleNamespace(after=0, start_seconds=0., state=[1.], context=[]))
    assert result.status == gds.DurationStatus.FEASIBLE
    assert result.seconds == 3.
    evidence = callbacks.transition_measurements[result.certificate]
    assert evidence["native_reported_duration_s"] == 2.2
    assert evidence["requested_duration_s"] == 3.
    assert evidence["measurement_source"] == "SOAP.OutputInfo.ACTUAL_DURATION"


def test_shared_schedule_materializes_measured_turns_without_moving_observations(tmp_path):
    from planner.plugins.scheduler.spacecraft.dynamics.callbacks import complete_projected_pointing

    value = source()
    del value.snapshot.config["transition"]["duration_grid_s"]
    goals = value.goals.get_items()
    actions = [Action(name=g.name, goal_id=g.name, kind=g.kind, target_id=g.target_id,
                      start_s=g.windows[0].start_s, duration_s=g.duration_s,
                      resources=g.resources, parameters=g.parameters) for g in goals]
    local = ScheduleCandidate(name="projected", snapshot=value.snapshot, goals=value.goals.clone(), actions=actions)
    controls, error = complete_projected_pointing(local, MeasuredFixture(tmp_path, required=2.2))
    assert error is None
    assert [a.start_s for a in local.actions if a.kind == "point"] == [5., 13.]
    assert [row["duration_s"] for row in controls if row["kind"] == "slew"] == [3., 3.]
    assert {a.goal_id for a in local.actions} == {g.name for g in local.goals.get_items()}


def test_measured_slew_waits_for_observed_angular_settling(tmp_path):
    class SettlingTwin(MeasuredFixture):
        def simulate_nominal(self, schedule, seed):
            output = super().simulate_nominal(schedule, seed)
            horizon = schedule.snapshot.horizon_s
            target = output.final_state["quaternion_wxyz"]
            # The native slew reports completion at two seconds. Its angular rate
            # first falls within the configured observation tolerance at five.
            for second in range(1, int(horizon)+1):
                output.telemetry.append({"table": "ephemeris", "time_s": second,
                                         **dict(zip(("quat_w", "quat_x", "quat_y", "quat_z"), target))})
                rate = [0. if second >= 5 else .1, 0., 0.]
                output.telemetry.append({"table": "telemetry", "time_s": second,
                                         **dict(zip(("omega_x", "omega_y", "omega_z"), rate))})
            output.final_state["angular_velocity_body_rad_s"] = rate
            return output

    value = source()
    del value.snapshot.config["transition"]["duration_grid_s"]
    callbacks = SpacecraftCallbacks(value.snapshot, value.goals.get_items(), SettlingTwin(tmp_path))
    result = callbacks.transition(SimpleNamespace(after=0, start_seconds=0., state=[1.], context=[]))
    assert result.status == gds.DurationStatus.FEASIBLE
    assert result.seconds == 5.
    receipt = callbacks.transition_measurements[result.certificate]
    assert receipt["native_reported_duration_s"] == 2.
    assert receipt["requested_duration_s"] == 5.
