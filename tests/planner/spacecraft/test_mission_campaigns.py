"""Годовой assignment и разные сетки локальных задач; TwinFixture не физическая модель."""

from copy import deepcopy

import pytest

from planner import MissionPlanner
from planner.runtime.registry import default_registry, engine_spec
from planner.domain import (DynamicConstraintFeedback, Goals, MissionProgress, MissionProject,
                                   ObservationGoal, TimeWindow, TwinRunResult, Violation)
from planner.domain.plans import require_checked
from planner.errors import PlannerError
from planner.plugins.outer.spacecraft.mission import allocate_mission
from planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
from planner.plugins.scheduler.mission import refine_next_window
from tests.fixtures.spacecraft import demo_intent
from planner.plugins.science.spacecraft.catalogue_inputs import generate_catalogue
from planner.plugins.scheduler.spacecraft.spacecraft_campaigns import campaign_windows


class TwinFixture:
    """Проверяет causal records и failure handling; динамику подтверждает native tutorial."""

    DOMAINS = ("spacecraft",)

    def __init__(self, fail_after=None):
        self.calls, self.fail_after = [], fail_after
        self.spec = engine_spec(type(self), "twin", "soap")

    def simulate_nominal(self, plan, seed):
        self.calls.append(plan.clone())
        success = self.fail_after is None or plan.snapshot.horizon_s <= self.fail_after
        ordered = sorted(plan.actions, key=lambda a: a.start_s)
        quat = ordered[-1].parameters["target_quaternion_wxyz"] if ordered else plan.snapshot.config["soap_payload"]["spacecraft"]["quaternion"]
        return TwinRunResult(name="fixture", schedule=plan, success=success, executed_actions=plan.actions if success else [],
            telemetry=[{"time_s": plan.snapshot.horizon_s, "battery_reserve_margin_ah": 10.}],
            final_state={"quaternion_wxyz": quat, "angular_velocity_body_rad_s": [0., 0., 0.]},
            feedback=DynamicConstraintFeedback(name="feedback", violations=[] if success else
                [Violation(name="synthetic-failure", code="FIXTURE_FAILURE", message="Отказ тестового L3")]))


def window(name, start, end, quantum=1., modes=None):
    return {"window_id": name, "mission_year": 1, "campaign_id": "test", "start_s": float(start),
            "end_s": float(end), "quantum_s": float(quantum), "allowed_modes": modes or ["point"]}


def test_year_catalogue_allocation_has_no_year_gds_matrix():
    intent = demo_intent()
    day = 86400.
    intent.snapshot.horizon_s, intent.snapshot.time_quantum_s = 365 * day, 60.
    sources = generate_catalogue(count=1000, modes=['point'] * 800 + ['scan_bkna'] * 100
                                 + ['scan_spacecraft'] * 50 + ['spectral_survey'] * 50)
    intent.snapshot.config["sources"] = sources
    sessions = [{"window_id": f"vlbi-{i}", "mission_year": 1, "start_s": d * day, "end_s": (d + 1) * day,
                 "locked": True} for i, d in enumerate((100, 200, 300))]
    intent.snapshot.config["reserved_windows"] = sessions
    groups = []
    survey = [s["source_id"] for s in sources if s["mode"] == "spectral_survey"]
    for index in range(2):
        groups.append({"group_id": f"survey-{index}", "goal_ids": survey[index * 25:(index + 1) * 25], "minimum_span_s": 14400.})
    intent.goals = Goals(name="year-program")
    for index, source in enumerate(sources):
        start = (index % 330) * day
        if source["source_id"] in survey:
            start = (50 if survey.index(source["source_id"]) < 25 else 150) * day
        duration = 1200. if source["mode"] == "point" else 600. if source["mode"] == "spectral_survey" else 3660.
        intent.goals.add(ObservationGoal(name=source["source_id"], target_id=source["source_id"], kind=source["mode"],
            duration_s=duration, resources=["spacecraft"], optional=source["low_priority_too"],
            windows=[TimeWindow(name="availability", start_s=start, end_s=start + 10 * day)],
            parameters={"scientific_value": source["scientific_value"]}))
    calendar = campaign_windows([{"campaign_id": "cold", "mission_year": 1, "start_s": 0., "end_s": 365 * day,
                                  "allowed_modes": ["point", "scan_bkna", "scan_spacecraft", "spectral_survey"]}], fixed_sessions=sessions)
    original = intent.to_dict()
    allocation = allocate_mission(intent, calendar, groups=groups, objective="scientific_value")
    assert allocation.status == "ALLOCATED" and allocation.summary["assigned_goal_count"] == 1000
    assert len(calendar) == 362 and allocation.summary["assignment_pairs"] < 10_000
    assert allocation.summary["full_gds_grid_cells_avoided"] > 400_000_000
    assert allocation.summary["physical_validation"] is False and intent.to_dict() == original
    assigned = {g: w["window_id"] for w in allocation.windows for g in w["goal_ids"]}
    assert all(len({assigned[g] for g in group["goal_ids"]}) == 1 for group in groups)
    assert not allocation.omitted_goal_ids
    assert type(allocation).from_dict(allocation.to_dict()).to_dict() == allocation.to_dict()


def test_capacity_infeasibility_and_whole_optional_group_omission():
    intent = demo_intent(exposure_s=1200., scan_count=2)
    intent.snapshot.horizon_s = 1200.
    for goal in intent.goals.get_items():
        goal.windows = [TimeWindow(name="w", start_s=0., end_s=1200.)]
    calendar = [window("only", 0., 1200.)]
    impossible = allocate_mission(intent, calendar)
    assert impossible.status == "INFEASIBLE_RELAXATION"
    ids = []
    for goal in intent.goals.get_items():
        goal.optional = True; ids.append(goal.name)
    omitted = allocate_mission(intent, calendar, groups=[{"group_id": "atomic", "goal_ids": ids, "minimum_span_s": 2400.}])
    assert omitted.status == "ALLOCATED" and omitted.omitted_goal_ids == sorted(ids)


def test_calendar_preserves_reservation_errors_and_accepts_touching_boundaries():
    intent = demo_intent(exposure_s=2., scan_count=1)
    intent.snapshot.horizon_s = 30.
    intent.snapshot.config["reserved_windows"] = [dict(window_id="fixed", start_s=10., end_s=20.)]
    with pytest.raises(PlannerError, match="0677_MISSION_CALENDAR_INVALID"):
        allocate_mission(intent, [{}])
    with pytest.raises(PlannerError, match="0678_MISSION_CALENDAR_OVERLAP") as caught:
        allocate_mission(intent, [window("clash", 15., 25.)])
    assert caught.value.details["window_id"] == "clash"
    calendar = [window("second", 20., 25.), window("first", 0., 10.)]
    allocation = allocate_mission(intent, calendar)
    assert [row["window_id"] for row in allocation.windows] == ["first", "second"]
    assert "goal_ids" not in calendar[0]


def mixed_grid_program():
    intent = demo_intent(exposure_s=1200., scan_count=2)
    intent.snapshot.horizon_s = 2520.
    goals = intent.goals.get_items()
    goals[0].windows = [TimeWindow(name="first", start_s=2., end_s=1202.)]
    goals[1].windows = [TimeWindow(name="second", start_s=1320., end_s=2520.)]
    calendar = [window("fine", 0., 1260., 1.), window("coarse", 1260., 2520., 60.)]
    return intent, calendar


def test_refinement_keeps_fine_prefix_when_next_grid_is_sixty_seconds(tmp_path):
    intent, calendar = mixed_grid_program()
    twin = TwinFixture()
    registry = default_registry()
    registry.engines[("scheduler", "gds")] = GdsScheduler(twin=twin)
    registry.engines[("twin", "soap")] = twin
    project = MissionProject(name="campaigns"); project.add_item(intent)
    planner = MissionPlanner(project, registry=registry, run_directory=tmp_path)
    twin = planner.registry.get('twin', 'soap')
    allocation = planner.run_task(intent, windows=calendar, groups=None, task='allocate_mission')
    first = planner.run_task(allocation, task='refine_mission')
    assert first.status == "PARTIAL" and first.schedule.snapshot.horizon_s == 1260.
    assert len(first.schedule.goals.get_items()) == 1
    original = first.to_dict()
    second = planner.run_task(first, task='refine_mission')
    assert second.status == "REFINED" and second.last_attempt is None
    assert [row["window_id"] for row in second.history] == ["fine", "coarse"]
    require_checked(second.schedule)
    assert second.schedule.snapshot.time_quantum_s == 1.
    assert second.schedule.diagnostics["planning_quantum_s"] == 60.
    assert second.schedule.diagnostics["gds_grid_cells"] == 21
    assert second.schedule.actions[0].start_s == 2. and second.schedule.actions[0].duration_s == 1200.
    assert second.schedule.actions[0].locked and first.to_dict() == original
    assert any(p.snapshot.horizon_s > 1260. and p.actions[0].start_s == 2. for p in twin.calls)
    assert second.schedule.name in {x.name for x in project.get_items()}
    assert MissionProgress.from_dict(second.to_dict()).to_dict() == second.to_dict()


def test_l3_failure_keeps_last_confirmed_prefix():
    intent, calendar = mixed_grid_program()
    allocation = allocate_mission(intent, calendar)
    twin = TwinFixture(fail_after=1260.)
    scheduler = GdsScheduler(twin=twin)
    first = refine_next_window(allocation, scheduler, twin)
    prior = deepcopy(first.schedule.to_dict())
    failed = refine_next_window(allocation, scheduler, twin, progress=first)
    assert failed.status == "REPAIR_REQUIRED" and [row["window_id"] for row in failed.history if row["status"] == "FEASIBLE"] == ["fine"]
    assert failed.schedule.to_dict() == prior and failed.last_attempt.status != "FEASIBLE"
    assert failed.history[-1]["violations"]
    mutated = allocation.clone(); mutated.windows[0]["goal_ids"] = []
    with pytest.raises(PlannerError, match="MISSION_ALLOCATION_INVALID"):
        refine_next_window(mutated, scheduler, twin)


def test_reserved_intervals_do_not_invent_an_experiment_or_observations():
    intent, _ = mixed_grid_program()
    intent.snapshot.horizon_s = 5040.
    sessions = [{"window_id": f"s{i}", "mission_year": 1, "start_s": float(a), "end_s": float(b), "locked": True}
                for i, (a, b) in enumerate(((0, 60), (120, 180)))]
    intent.snapshot.config["reserved_windows"] = sessions
    for goal in intent.goals.get_items():
        goal.windows = [TimeWindow(name="later", start_s=180., end_s=5040.)]
    allocation = allocate_mission(intent, [window("after-sessions", 180., 5040., 60.)])
    twin = TwinFixture()
    progress = refine_next_window(allocation, GdsScheduler(twin=twin), twin)
    assert progress.status == 'REFINED'
    assert all(a.start_s >= 180. for a in progress.schedule.actions if a.kind == 'point')


def test_materialized_fixed_sessions_are_replayed_before_science_window():
    from planner.domain import Action, BlockContract, ScheduleCandidate
    from planner.domain.hierarchy import configuration_hash
    from planner.domain.plans import freeze_selection, insert_block
    from planner.plugins.scheduler.checker import check_schedule

    intent = demo_intent(exposure_s=3., scan_count=3)
    intent.snapshot.horizon_s = 100.
    intent.snapshot.config["reserved_windows"] = [
        {"window_id": f"s{i}", "mission_year": 1, "start_s": a, "end_s": b, "locked": True}
        for i, (a, b) in enumerate(((0., 6.), (6., 12.)))]
    twin = TwinFixture()
    placed = ScheduleCandidate(name="fixed", snapshot=intent.snapshot.clone(), goals=Goals(name="fixed-goals"))
    for i, start in enumerate((2., 7.)):
        goal = intent.goals.get_items()[i].clone()
        goal.windows = [TimeWindow(name="fixed", start_s=start, end_s=start + 3.)]
        goals = Goals(name="block-goals"); goals.add(goal)
        action = Action(name=goal.name, goal_id=goal.name, kind=goal.kind, target_id=goal.target_id,
                        start_s=start, duration_s=3., resources=goal.resources, parameters=goal.parameters)
        checked = check_schedule(ScheduleCandidate(name="block", snapshot=intent.snapshot.clone(), goals=goals, actions=[action]),
                                 dynamics=True, twin=twin)
        node = freeze_selection(checked, [action.name], name=f"session-{i}", contract=BlockContract(
            name="contract", validated_config_hashes=[configuration_hash(intent.snapshot)]))
        node.provenance["fixed_window_id"] = f"s{i}"
        placed = insert_block(placed, node, start, {}, name=f"placed-{i}")
    future = intent.goals.get_items()[2].clone()
    future.windows = [TimeWindow(name="future", start_s=30., end_s=33.)]
    intent.goals = placed.goals.clone(); intent.goals.add(future)
    intent.blocks = [p.clone() for p in placed.blocks]
    allocation = allocate_mission(intent, [window("science", 20., 100.)])
    assert allocation.summary["fixed_goal_count"] == 2 and allocation.summary["task_count"] == 1
    result = refine_next_window(allocation, GdsScheduler(twin=twin), twin)
    require_checked(result.schedule)
    assert result.status == "REFINED"
    assert [a.to_dict() for a in result.schedule.actions[:2]] == [a.to_dict() for a in placed.actions]
    assert len(result.schedule.blocks) == 2 and len(result.schedule.actions) == 3


def test_group_span_is_checked_after_real_gds_ordering():
    intent = demo_intent(exposure_s=3., scan_count=2)
    twin = TwinFixture()
    allocation = allocate_mission(intent, [window("group", 0., 12.)], groups=[{
        "group_id": "two-points", "goal_ids": [g.name for g in intent.goals.get_items()],
        "minimum_span_s": 6., "maximum_span_s": 6.}])
    assert allocation.status == "ALLOCATED"
    # Фиксированные окна экспозиций 2–5 и 7–10 дают span 8 s, а не 6 s.
    result = refine_next_window(allocation, GdsScheduler(twin=twin), twin)
    assert result.status == "REPAIR_REQUIRED" and result.schedule is None
    assert result.last_attempt.checked_hash is None
    error, = result.last_attempt.violations
    assert error.code == "0688_MISSION_GROUP_NOT_CONFIRMED" and error.observed == 8.
    assert "превышает" in error.message
    assert result.history[-1]["validated_until_s"] == 0.

    # Удержания 0–2 и 5–7 с принадлежат группе. Второе не прерывает наблюдение.
    intent.snapshot.config["transition"]["idle_hold_parameters"] = {"additional_power_w": 1.}
    allocation = allocate_mission(intent, [window("group", 0., 12.)], groups=[{
        "group_id": "two-points", "goal_ids": list(intent.goals.get_all()),
        "minimum_span_s": 10., "maximum_span_s": 10.}])
    result = refine_next_window(allocation, GdsScheduler(twin=twin), twin)
    assert result.status == "REFINED"
    require_checked(result.schedule)
    assert [(a.start_s, a.get_end_s()) for a in result.schedule.actions
            if a.kind == "attitude_hold"] == [(0., 2.), (5., 7.)]
