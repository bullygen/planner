"""Условия процедур на нескольких синтетических отсчётах; SOAP/миссии не запускаются."""
from types import SimpleNamespace

import pytest

from planner.domain import Action, ConstraintSpec, DynamicConstraintFeedback, Goals, ObservationGoal, ScheduleCandidate, TwinRunResult
from planner.domain.simulation.routine_conditions import condition_spec, first_termination, sample_value
from planner.errors import PlannerError


def rule(source="elapsed >= 1", *, fields=None, units=None, state_source="clock", **extra):
    return ConstraintSpec(name="condition", kind="hard", expression={"kind": "formula", "source": source,
        "state_source": state_source, "state_fields": fields or {}, **extra}, units=units if units is not None else {"elapsed": "s"}).to_dict()


def spacecraft_result(condition, phase="abort"):
    from tests.fixtures.procedures import routine_input as fixture
    intent, _, _ = fixture("spacecraft")
    snapshot = intent.snapshot
    snapshot.horizon_s = 4.
    snapshot.config.update(resources={"battery": {"initial_charge_ah": 2., "reserve_ah": .1},
        "storage": {"capacity_bytes": [100.], "initial_used_bytes": [0.]}, "initial_propellant_kg": 10.},
        wheel_momentum_limits_nms=[5.])
    goals, actions = Goals(name="goals"), []
    for name, start, duration in (("before", 0., 1.), ("routine", 1., 2.), ("after", 3., 1.)):
        params = {"routine_" + ("abort_conditions" if phase == "abort" else "preconditions"): [condition]} if name == "routine" else {}
        goals.add(ObservationGoal(name=name, kind="observe", target_id="target", duration_s=duration, parameters=params))
        actions.append(Action(name=name, goal_id=name, kind="observe", target_id="target", start_s=start, duration_s=duration))
    schedule = ScheduleCandidate(name="plan", snapshot=snapshot, goals=goals, actions=actions)
    resources = [{"time_s": float(t), "battery_charge_ah": 2. - .5*t} for t in (1, 2, 3, 4)]
    telemetry = []
    for t in range(5):
        telemetry.extend([{"table": "telemetry", "time_s": float(t), "omega_x": .1*t, "omega_y": .2, "omega_z": .3, "rw_1": .4},
                          {"table": "ephemeris", "time_s": float(t), "quat_w": 1., "quat_x": 0., "quat_y": 0., "quat_z": 0.}])
    return schedule, TwinRunResult(name="forecast", schedule=schedule.clone(), success=True,
        executed_actions=[a.clone() for a in actions], telemetry=[*telemetry, *resources], telemetry_units={"battery_charge_ah": "A h"},
        final_state={"angular_velocity_body_rad_s": [99., 99., 99.]},
        feedback=DynamicConstraintFeedback(name="feedback", resource_profiles=resources))


def test_soap_abort_preserves_actual_cut_state_and_only_completed_science():
    from planner.plugins.twin.spacecraft.telemetry.routine_monitor import monitor_spacecraft
    condition = rule("charge < 5400", fields={"charge": "battery_charge_ah"}, units={"charge": "C"}, state_source="spacecraft_resources")
    schedule, result = spacecraft_result(condition)
    original = schedule.to_dict()
    result = monitor_spacecraft(schedule, result)
    assert not result.success and [a.name for a in result.executed_actions] == ["before"]
    assert result.final_state["time_s"] == 2. and result.final_state["complete_at_boundary"]
    assert result.final_state["angular_velocity_body_rad_s"] == [.2, .2, .3]
    assert result.final_state["quaternion_wxyz"] == [1., 0., 0., 0.]
    assert result.feedback.violations[-1].code == "1069_ROUTINE_ABORT"
    assert result.feedback.violations[-1].observed["values"]["charge"] == pytest.approx(3600.)
    assert max(row["time_s"] for row in result.telemetry) == 2.
    assert max(row["time_s"] for row in result.feedback.resource_profiles) == 2.
    assert schedule.to_dict() == original


def test_dynamic_precondition_is_checked_at_entry_not_last_state():
    from planner.plugins.twin.spacecraft.telemetry.routine_monitor import monitor_spacecraft
    condition = rule("charge >= 2", fields={"charge": "battery_charge_ah"}, units={"charge": "A h"}, state_source="spacecraft_resources")
    schedule, result = spacecraft_result(condition, "precondition")
    result = monitor_spacecraft(schedule, result)
    assert result.final_state["time_s"] == 1.
    assert result.feedback.violations[-1].code == "1087_ROUTINE_PRECONDITION"
    assert [a.name for a in result.executed_actions] == ["before"]


def test_missing_entry_sample_cannot_be_interpolated_or_treated_as_success():
    from planner.plugins.twin.spacecraft.telemetry.routine_monitor import monitor_spacecraft
    schedule, result = spacecraft_result(rule())
    result.telemetry = [row for row in result.telemetry if row.get("table") != "telemetry" or row["time_s"] != 1.]
    with pytest.raises(PlannerError, match="ROUTINE_STATE_UNAVAILABLE"):
        monitor_spacecraft(schedule, result)


def test_units_and_non_boolean_scores_are_rejected():
    action = Action(name="a", goal_id="a", kind="observe", target_id="target", start_s=0., duration_s=2.)
    sample = {"time_s": 0., "values": {"charge": 2.}, "units": {"charge": "A h"}}
    with pytest.raises(PlannerError, match="UNIT_INCOMPATIBLE"):
        spec = condition_spec(rule("x > 1", fields={"x": "charge"}, units={"x": "J"}, state_source="spacecraft_resources"))
        sample_value(spec, action, sample)
    with pytest.raises(PlannerError, match="ROUTINE_CONDITION_INVALID"):
        sample_value(condition_spec(rule("elapsed + 1")), action, sample)


def test_factory_rejects_other_snapshot_state_and_unknown_station():
    from tests.fixtures.procedures import routine_input as fixture
    from tests.fixtures.procedures import instantiate
    intent, definition, engines = fixture()
    definition.abort_conditions = ["condition"]
    for condition in (rule("x > 0", fields={"x": "charge"}, units={"x": "A h"}, state_source="spacecraft_resources"),
                      rule("x > 0", fields={"x": "az_deg"}, units={"x": "deg"}, state_source="antenna_station", state_selector={"station_id": "unknown"})):
        with pytest.raises(PlannerError, match="ROUTINE_STATE_SOURCE_UNSUPPORTED"):
            instantiate(intent, definition, engines, constraints={"condition": ConstraintSpec.from_dict(condition)})


def test_earliest_event_is_selected_across_overlapping_actions():
    schedule, _ = spacecraft_result(rule("elapsed >= 1"))
    long = schedule.actions[1]; long.start_s = 0.; long.duration_s = 4.
    other = schedule.actions[2]; other.start_s = 1.; other.duration_s = 2.
    schedule.goals.get("routine").parameters["routine_abort_conditions"] = [rule("elapsed >= 3")]
    schedule.goals.get("after").parameters["routine_abort_conditions"] = [rule("elapsed >= 1")]

    def samples(action, condition, entry):
        # A provider must not change the checked rule or the next evaluation.
        condition["expression"]["source"] = "True"
        for t in range(int(action.duration_s)):
            yield {"time_s": action.start_s + t, "values": {}, "units": {}}

    before = schedule.goals.to_dict()
    report = {}
    event = first_termination(schedule, samples, assessment=report)
    assert schedule.goals.to_dict() == before
    assert event["action_id"] == "after" and event["time_s"] == 2.
    rows = {row['action_id']: row for row in report['checks']}
    assert rows['routine']['samples'] is None and rows['routine']['ranges'] == {}
    assert rows['routine']['not_retained_reason'] == 'extends_after_termination'
    assert rows['after']['last_s'] == report['termination_s'] == 2.
    assert not report['complete'] and report['examined_samples'] == 6


def test_antenna_abort_keeps_velocity_and_l2_rejects_same_physical_placement(monkeypatch):
    from tests.fixtures.antenna import checked_plan
    from planner.plugins.scheduler.checker import check_schedule
    from planner.plugins.twin.antenna.antennaarray import AntennaTwin
    from planner.domain.plans import schedule_hash
    plan = checked_plan(monkeypatch)
    condition = rule("az > 5.05", fields={"az": "az_deg"}, units={"az": "deg"}, state_source="antenna_station", state_selector={"station_id": "*"})
    plan.goals.get("scan").parameters["routine_abort_conditions"] = [condition]
    structural = check_schedule(plan)
    assert structural.status == "FEASIBLE"
    result = AntennaTwin().simulate_nominal(structural)
    assert not result.success and result.executed_actions == []
    assert result.feedback.violations[-1].time_range == [11., 11.]
    assert result.final_state["A"]["az_deg"] == pytest.approx(5.1)
    assert result.final_state["A"]["az_velocity_deg_s"] == pytest.approx(.1)
    checked = check_schedule(structural, dynamics=True)
    assert checked.status == "INFEASIBLE" and "1069_ROUTINE_ABORT" in {v.code for v in checked.violations}
    assert structural.checked_hash == schedule_hash(structural)


def test_callback_does_not_apply_state_condition_to_unknown_domain_history(monkeypatch):
    import gds
    from tests.fixtures.antenna import checked_plan
    import planner.plugins.scheduler.antenna.tracking.callbacks as callbacks
    plan = checked_plan(monkeypatch)
    monkeypatch.setattr(callbacks, "visibility", lambda *args, **kwargs: {"visible": True})
    goal = plan.goals.get("scan")
    goal.parameters["routine_preconditions"] = [rule("az > 100", fields={"az": "az_deg"}, units={"az": "deg"}, state_source="antenna_station", state_selector={"station_id": "*"})]
    class Providers:
        def set_duration_provider(self, value, *args): self.operation = value
        def set_transition_provider(self, value, *args): self.transition = value
    providers = Providers()
    stations = plan.snapshot.config["stations"]
    sources = {source["source_id"]: source for source in plan.snapshot.config["sources"]}
    callbacks.install_callbacks(providers, plan.snapshot, [goal], sources, stations)
    initial = callbacks.scheduler_state_vector(stations, sources)
    request = SimpleNamespace(after=0, state=initial, start_seconds=10.)
    assert providers.operation(request).status == gds.DurationStatus.FEASIBLE
    movement = providers.transition(SimpleNamespace(after=0, state=initial, start_seconds=0.))
    assert movement.status == gds.DurationStatus.FEASIBLE and movement.end_state[-1] == 1.
    request.state = movement.end_state
    refused = providers.operation(request)
    assert refused.status == gds.DurationStatus.INFEASIBLE and "1087_ROUTINE_PRECONDITION" in refused.diagnostic


@pytest.mark.parametrize("threshold,feasible", [(4.9, True), (100., False)])
def test_native_gds_checks_conditions_after_transition_not_during_domain_compilation(monkeypatch, threshold, feasible):
    from tests.fixtures.antenna import checked_plan
    from planner.domain import ExperimentIntent
    from planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
    import planner.plugins.scheduler.antenna.tracking.callbacks as callbacks
    plan = checked_plan(monkeypatch)
    monkeypatch.setattr(callbacks, "visibility", lambda *args, **kwargs: {"visible": True})
    plan.goals.get("scan").parameters["routine_preconditions"] = [rule(f"az > {threshold}",
        fields={"az": "az_deg"}, units={"az": "deg"}, state_source="antenna_station", state_selector={"station_id": "*"})]
    intent = ExperimentIntent(name="intent", snapshot=plan.snapshot, goals=plan.goals)
    problem, _ = GdsScheduler().compile(intent)
    compiled = problem.compile()
    position = next(index for index, placement in enumerate(compiled.domains[0]) if placement.start == 10)
    assert compiled.evaluate([position]).feasible is feasible


def test_compiler_requires_runtime_condition_capability():
    from tests.fixtures.procedures import routine_input as fixture
    from tests.fixtures.procedures import instantiate
    intent, definition, _ = fixture()
    definition.abort_conditions = ["condition"]
    engines = SimpleNamespace(resolve=lambda kind, snapshot: SimpleNamespace(spec=SimpleNamespace(
        name=getattr(snapshot.profile, kind), capabilities={})))
    with pytest.raises(PlannerError, match="ENGINE_CAPABILITY_MISSING"):
        instantiate(intent, definition, engines, constraints={"condition": ConstraintSpec.from_dict(rule())})
