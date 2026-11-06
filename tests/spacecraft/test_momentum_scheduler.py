"""L2 spacecraft/svlbi: настоящий GDS, детерминированный oracle только для контрактных тестов.

Oracle не является физической моделью маховиков. Native приёмку выполняет
отдельный tutorial на SOAP; здесь проверяется перебор, feedback, окна и past.
"""

import pytest

from mission_planner.domain import DynamicConstraintFeedback, Goals, TwinRunResult, Violation
from mission_planner.errors import PlannerError
from mission_planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
from mission_planner.scenarios.spacecraft.spacecraft_propulsion import demo_intent


def intent(*, scenario='spacecraft'):
    """Короткая задача разгрузки; КРСДБ получает собственный явный ground input."""
    source = demo_intent()
    source.scenario.scenario = scenario
    if scenario == 'svlbi':
        # L4/видимости здесь не считаются, но обязательный вход наземного
        # сегмента должен оставаться корректным и для проверки L2.
        source.scenario.config.update(array_id='literal-momentum-array', stations=[{
            'station_id': 'literal-station', 'ecef_m': [6378137., 0., 0.],
            'bands': ['GP3'], 'sefd_jy': {'GP3': 2000.},
            'availability': [[0., 300.]], 'min_elevation_deg': 10.,
            'provenance': {'synthetic': True},
        }])
    dump, stabilize = source.goals.get_items()[:2]
    source.scenario.config["constraints"] = []
    source.scenario.config["transition"]["idle_hold_parameters"] = {"additional_power_w": 0.}
    source.scenario.config["momentum_management"] = {
        "start_grid_s": [130., 1.], "duration_grid_s": [1., 20.], "max_dumps": 1,
        "max_candidates": 20, "max_duration_updates": 2, "selection_order": "first_feasible_in_grid_order",
        "template": {"policy": "nominal", "delta_v_measure": "total",
            "target_quaternion_wxyz": stabilize.parameters["target_quaternion_wxyz"],
            "pointing_tolerance_rad": 1e-5, "wheel_residual_limits_nms": [1e-6]*4,
            "angular_rate_limit_rad_s": 1e-7, "dump_power_w": 0., "stabilization_power_w": 0.}}
    goals = Goals(name="science")
    goals.add(source.goals.get("point-0").clone())
    source.goals = goals
    return source


class DumpFixture:
    """Заранее заданные события требуют разгрузок; это тест причинного протокола."""
    def __init__(self, crossings=(100.,)):
        self.crossings, self.calls = crossings, []

    def simulate_nominal(self, schedule, seed=42):
        self.calls.append(schedule.clone())
        dumps = [a for a in schedule.actions if a.kind == "momentum_dump"]
        errors, durations = [], {}
        for i, t in enumerate(self.crossings):
            lower = self.crossings[i-1] if i else 0.
            if schedule.scenario.horizon_s >= t and not any(lower <= a.start_s < a.get_end_s() < t for a in dumps):
                errors.append(Violation(name=f"wheel-{i}", code="WHEEL_SATURATION", message="fixture", time_range=[t, t]))
        for dump in dumps:
            durations[dump.parameters["stabilization_goal_id"]] = 79.
            if dump.duration_s < 20.:
                errors.append(Violation(name=dump.name, code="DUMP_NOT_COMPLETED", message="fixture"))
        for stabilization in (a for a in schedule.actions if a.kind == "stabilize_after_dump"):
            if stabilization.duration_s < 79.:
                errors.append(Violation(name=stabilization.name, code="STABILIZATION_TOO_SHORT", message="fixture"))
        return TwinRunResult(name="fixture", schedule=schedule.clone(), success=not errors,
            executed_actions=[a.clone() for a in schedule.actions] if not errors else [],
            final_state={"quaternion_wxyz": schedule.scenario.config["soap_payload"]["spacecraft"]["quaternion"],
                         "angular_velocity_body_rad_s": [0., 0., 0.]},
            feedback=DynamicConstraintFeedback(name="feedback", violations=errors, realized_durations=durations))


@pytest.mark.parametrize("scenario", ["spacecraft", "svlbi"])
def test_saturation_inserts_dump_and_recompiles_measured_stabilization(scenario):
    source, model = intent(scenario=scenario), DumpFixture()
    original = source.to_dict()
    result = GdsScheduler(spacecraft_twin=model).plan(source)
    assert result.status == "FEASIBLE", result.to_dict()
    dump = next(a for a in result.actions if a.kind == "momentum_dump")
    stabilize = next(a for a in result.actions if a.kind == "stabilize_after_dump")
    assert (dump.start_s, dump.duration_s, stabilize.start_s, stabilize.duration_s) == (1., 20., 21., 79.)
    attempts = result.diagnostics["momentum_search"]["attempts"]
    assert attempts[0]["start_indices"] == []
    assert any(a.get("reason") == "GOAL_WINDOW_EMPTY" for a in attempts)
    assert any(a["duration_update"] > 0 for a in attempts)
    assert source.to_dict() == original
    assert [a.to_dict() for a in model.calls[-1].actions] == [a.to_dict() for a in result.actions]


def test_outer_request_can_dump_before_any_saturation_and_survives_repair():
    source, model = intent(), DumpFixture(crossings=())
    source.decisions["dump_start_indices"] = [1]
    solver = GdsScheduler(spacecraft_twin=model)
    result = solver.plan(source)
    assert result.status == "FEASIBLE"
    assert result.diagnostics["momentum_search"]["trigger"] == "outer_request"
    assert result.repaired_decisions["dump_start_indices"] == [1]
    repaired = solver.repair(result, DynamicConstraintFeedback(name="unchanged"))
    assert repaired.status == "FEASIBLE"
    assert len([a for a in repaired.actions if a.kind == "momentum_dump"]) == 1
    assert repaired.repaired_decisions["dump_start_indices"] == [1]


def test_no_saturation_does_not_insert_unrequested_dump():
    result = GdsScheduler(spacecraft_twin=DumpFixture(())).plan(intent())
    assert result.status == "FEASIBLE"
    assert not any(a.kind == "momentum_dump" for a in result.actions)
    assert result.diagnostics["momentum_search"]["trigger"] == "not_needed"


def test_session_defers_future_requests_and_preserves_previous_dump_constraints():
    """Два окна: будущий индекс не исполняется раньше, первый dump не теряется."""
    from mission_planner.domain import TimeWindow
    from mission_planner.plugins.outer.svlbi import allocate_session
    from mission_planner.plugins.scheduler.mission import refine_next_window

    source, twin = intent(scenario='svlbi'), DumpFixture(())
    source.scenario.horizon_s = 285.
    first = source.goals.get_items()[0]
    first.windows = [TimeWindow(name="first", start_s=110., end_s=113.)]
    second = first.clone(); second.name = "second"
    second.windows = [TimeWindow(name="second", start_s=280., end_s=283.)]
    source.goals.add(second)
    source.scenario.config["momentum_management"].update(start_grid_s=[141., 1.], duration_grid_s=[20.])
    source.decisions["dump_start_indices"] = [0, 1]
    original = source.to_dict()
    windows = [{"window_id": "first", "start_s": 0., "end_s": 140., "quantum_s": 1., "goal_ids": [first.name]},
               {"window_id": "second", "start_s": 140., "end_s": 285., "quantum_s": 1., "goal_ids": [second.name]}]
    allocation = allocate_session(source, windows)
    scheduler = GdsScheduler(twin)
    progress = refine_next_window(allocation, scheduler, twin)
    assert progress.status == "PARTIAL"
    assert progress.history[0]["momentum_search"]["pending_start_indices"] == [0]
    initial = [a.to_dict() for a in progress.schedule.actions]
    progress = refine_next_window(allocation, scheduler, twin, progress=progress)
    assert progress.status == "REFINED", progress.last_attempt.to_dict()
    assert sorted(a.start_s for a in progress.schedule.actions if a.kind == "momentum_dump") == [1., 141.]
    assert len([c for c in progress.schedule.scenario.config["constraints"] if c.get("generated_momentum_dump")]) == 2
    assert progress.schedule.repaired_decisions["dump_start_indices"] == [0, 1]
    assert "refinement_scope" not in progress.schedule.repaired_decisions
    assert all(a.locked for a in progress.schedule.actions if a.start_s < 140.)
    assert [(a["goal_id"], a["start_s"], a["duration_s"], a["parameters"]) for a in initial] == [
        (a.goal_id, a.start_s, a.duration_s, a.parameters) for a in progress.schedule.actions if a.start_s < 140.]
    assert source.to_dict() == original


def test_initial_limit_uses_input_before_first_native_output():
    from mission_planner.plugins.twin.spacecraft.spacecraft_wheels import initial_wheel_violations
    from mission_planner.scenarios.spacecraft.spacecraft_propulsion import automatic_demo_intent
    source = automatic_demo_intent()
    payload = source.scenario.config["soap_payload"]
    assert not initial_wheel_violations(payload, [.9]*4, 140.)
    payload["control_systems"]["reaction_wheels"]["parameters"][0]["initial_speed"][0] = 100.
    errors = initial_wheel_violations(payload, [.9]*4, 140.)
    assert errors[0].code == "WHEEL_INITIAL_LIMIT"
    assert errors[0].observed == pytest.approx(2.388)
    assert errors[0].time_range == [0., 140.]


def test_multiple_dumps_are_selected_with_whole_prefix_and_suffix():
    source, model = intent(), DumpFixture((100., 250.))
    source.scenario.horizon_s = 285.
    goal = source.goals.get("point-0")
    goal.windows[0].set({"start_s": 280., "end_s": 283.})
    source.scenario.config["momentum_management"].update(start_grid_s=[1., 140.], duration_grid_s=[20.],
                                                       max_dumps=2, max_candidates=16)
    result = GdsScheduler(spacecraft_twin=model).plan(source)
    assert result.status == "FEASIBLE", result.to_dict()
    assert [a.start_s for a in result.actions if a.kind == "momentum_dump"] == [1., 140.]
    assert len([a for a in model.calls[-1].actions if a.kind == "stabilize_after_dump"]) == 2


def test_budget_exhaustion_is_not_infeasibility_proof():
    source = intent()
    source.scenario.config["momentum_management"]["max_candidates"] = 1
    result = GdsScheduler(spacecraft_twin=DumpFixture()).plan(source)
    assert result.status == "TIMEOUT" and result.checked_hash is None
    assert result.diagnostics["momentum_search"]["budget_exhausted"]
    assert not result.diagnostics["momentum_search"]["global_optimum_proven"]
    assert "MOMENTUM_SEARCH_EXHAUSTED" in {v.code for v in result.violations}


def test_l1_decision_variable_requests_early_dump_and_roundtrips_repaired_genome():
    from mission_planner.domain import PlanEvaluation
    from mission_planner.plugins.outer.optimization.nsga import DecisionCodec
    source = intent()
    source.decisions["dump_start_indices"] = [-1]
    codec = DecisionCodec(source, [{"kind": "decision", "path": ["dump_start_indices", 0],
                                   "type": "int", "bounds": [-1, 1]}])
    requested = codec.decode([1.])
    assert requested.decisions["dump_start_indices"] == [1]
    schedule = GdsScheduler(spacecraft_twin=DumpFixture(())).plan(requested)
    assert schedule.status == "FEASIBLE"
    evaluation = PlanEvaluation(name="early-dump", schedule=schedule, feasible=True)
    assert codec.repaired([1.], evaluation).tolist() == [1.]
    assert source.decisions["dump_start_indices"] == [-1]


def test_locked_pair_remains_intact_in_local_repair():
    solver = GdsScheduler(spacecraft_twin=DumpFixture())
    result = solver.plan(intent())
    original = [a.to_dict() for a in result.actions if a.kind in ("momentum_dump", "stabilize_after_dump")]
    for action in result.actions:
        if action.kind in ("momentum_dump", "stabilize_after_dump"):
            action.locked = True
    saved = [a.to_dict() for a in result.actions if a.locked]
    repaired = solver.repair(result, DynamicConstraintFeedback(name="none"), window_s=[100., 140.], goal_ids=["point-0"])
    assert repaired.status == "FEASIBLE", repaired.to_dict()
    assert [a.to_dict() for a in repaired.actions if a.locked] == saved
    assert len(original) == 2


def test_reordered_grid_cannot_reinterpret_a_locked_dump_as_a_future_request():
    solver = GdsScheduler(spacecraft_twin=DumpFixture())
    result = solver.plan(intent())
    for action in result.actions:
        if action.kind in ("momentum_dump", "stabilize_after_dump"):
            action.locked = True
    result.scenario.config["momentum_management"]["start_grid_s"] = [1., 130.]
    # Индекс 1 раньше обозначал выполненный старт 1 s, теперь означает 130 s.
    result.repaired_decisions["dump_start_indices"] = [1]
    failed = solver.repair(result, DynamicConstraintFeedback(name="request"), window_s=[100., 140.], goal_ids=["point-0"])
    assert failed.status != "FEASIBLE"
    result.repaired_decisions["dump_start_indices"] = [0]
    unchanged = solver.repair(result, DynamicConstraintFeedback(name="existing"), window_s=[100., 140.], goal_ids=["point-0"])
    assert unchanged.status == "FEASIBLE"
    assert len([a for a in unchanged.actions if a.kind == "momentum_dump"]) == 1


@pytest.mark.parametrize("mutation,code", [
    ("duplicate", "MOMENTUM_CONFIG_INVALID"), ("nonfinite", "MOMENTUM_CONFIG_INVALID"),
    ("request", "MOMENTUM_DECISION_INVALID"), ("past", "MOMENTUM_DECISION_INVALID"),
    ("antenna", "MOMENTUM_SCENARIO_INVALID"), ("no_physics", "MOMENTUM_PHYSICS_REQUIRED")])
def test_invalid_search_contract_is_rejected_before_native(mutation, code):
    source, model = intent(), DumpFixture()
    config = source.scenario.config["momentum_management"]
    if mutation == "duplicate": config["start_grid_s"] = [1., 1.]
    elif mutation == "nonfinite": config["duration_grid_s"] = [float("inf")]
    elif mutation == "request": source.decisions["dump_start_indices"] = [8]
    elif mutation == "past":
        source.decisions["dump_start_indices"] = [1]
        source.scenario.config["past_until_s"] = 10.
    elif mutation == "antenna": source.scenario.scenario = "antennaarray"
    with pytest.raises(PlannerError, match=code):
        GdsScheduler(spacecraft_twin=model, physical_checks=mutation != "no_physics").plan(source)
    assert not model.calls
