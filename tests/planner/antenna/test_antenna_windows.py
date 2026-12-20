"""Три коротких синтетических скана: окно, полный prefix, отказ и MSB resume."""

import pytest

from planner import MissionPlanner
from planner.domain import MissionProgress, MissionProject, TimeWindow
from planner.domain.plans import require_checked
from planner.errors import PlannerError
from planner.plugins.outer.antenna.antenna import allocate_antenna
from planner.plugins.scheduler.antenna.antenna_windows import AntennaWindowScheduler
from tests.fixtures.antenna import demo_intent


def program():
    intent = demo_intent(scan_count=3)
    intent.snapshot.config["max_gds_grid_cells"] = 30
    intent.snapshot.profile.scheduler = "antenna_windows"
    intent.snapshot.config["antenna_windows"] = {"window_duration_s": 120.}
    return intent


def test_automatic_windows_have_small_matrices_and_unchanged_epoch(monkeypatch):
    from planner.plugins.twin.antenna.antennaarray import AntennaTwin
    init = AntennaTwin.__init__
    models = []

    def track(model):
        models.append(model)
        init(model)

    monkeypatch.setattr(AntennaTwin, '__init__', track)
    intent = program()
    original = intent.to_dict()
    plan = AntennaWindowScheduler().plan(intent)
    require_checked(plan)
    assert len(models) == 1
    assert plan.snapshot.epoch_utc == intent.snapshot.epoch_utc
    assert plan.snapshot.horizon_s == 420. and len(plan.actions) == 3
    assert plan.diagnostics["antenna_windows"]["status"] == "REFINED"
    assert plan.diagnostics["antenna_windows"]["max_gds_grid_cells"] == 24
    assert [h["assigned_goal_ids"] for h in plan.diagnostics["antenna_windows"]["history"]] == [["scan-0"], ["scan-1"], ["scan-2"], []]
    assert all(a.locked for a in plan.actions) and intent.to_dict() == original


def test_public_resume_preserves_last_confirmed_prefix_on_future_outage(monkeypatch):
    intent = program()
    intent.snapshot.config["stations"][0]["unavailable"] = [[240., 420.]]
    planner = MissionPlanner(MissionProject(name="windows-test"))
    selected = planner.registry.resolve('twin', intent.snapshot)
    simulate = selected.simulate_nominal
    horizons = []

    def replay(plan, seed):
        horizons.append(plan.snapshot.horizon_s)
        return simulate(plan, seed)

    monkeypatch.setattr(selected, 'simulate_nominal', replay)
    allocation = planner.run_task(intent, window_duration_s=120., task='allocate_antenna_windows')
    first = planner.run_task(allocation, task='refine_mission')
    assert 120. in horizons
    first_record = first.schedule.actions[0].to_dict()
    second = planner.run_task(MissionProgress.from_dict(first.to_dict()), task='refine_mission')
    assert second.processed_window_ids == ["antenna-0000", "antenna-0001"]
    assert {**first_record, "locked": True} == second.schedule.actions[0].to_dict()
    failed = planner.run_task(second, task='refine_mission')
    assert failed.status == "REPAIR_REQUIRED" and failed.schedule.to_dict() == second.schedule.to_dict()
    assert failed.provenance["validated_until_s"] == 240. and failed.last_attempt.status != "FEASIBLE"


def test_ambiguous_assignment_requires_temporal_decision_and_budget_is_preallocation():
    intent = program()
    explicit = allocate_antenna(intent, window_duration_s=120.).windows
    intent.goals.get("scan-0").windows = [TimeWindow(name="wide", start_s=0., end_s=420.)]
    with pytest.raises(PlannerError, match="ANTENNA_WINDOW_ASSIGNMENT_REQUIRED"):
        allocate_antenna(intent, window_duration_s=120.)
    intent.decisions["preferred_starts_s"] = {"scan-0": 60.}
    with pytest.raises(PlannerError, match="ANTENNA_WINDOW_ASSIGNMENT_REQUIRED"):
        allocate_antenna(intent, window_duration_s=120.)
    intent.decisions["preferred_starts_s"]["scan-0"] = 200.
    allocation = allocate_antenna(intent, windows=explicit)
    assert allocation.assignments["antenna-0000"] == ["scan-0"]
    with pytest.raises(PlannerError, match="COMPUTE_BUDGET"):
        allocate_antenna(intent, window_duration_s=5., max_windows=2)
    intent.snapshot.config["max_gds_grid_cells"] = 20
    with pytest.raises(PlannerError, match="COMPUTE_BUDGET"):
        allocate_antenna(intent, windows=allocation.windows)


@pytest.mark.parametrize("mutation", ["duplicate", "gap", "grid", "missing"])
def test_explicit_windows_reject_lost_goals_and_invalid_boundaries(mutation):
    intent = program()
    windows = allocate_antenna(intent, window_duration_s=120.).windows
    if mutation == "duplicate": windows[1]["goal_ids"].append("scan-0")
    if mutation == "gap": windows[1]["start_s"] += 5.
    if mutation == "grid": windows[0]["quantum_s"] = 7.
    if mutation == "missing": windows[1]["goal_ids"] = []
    with pytest.raises(PlannerError, match="ANTENNA_WINDOWS_INVALID"):
        allocate_antenna(intent, windows=windows)


def test_new_catalogue_needs_no_allocation_hints():
    intent = program()
    for goal in intent.goals.get_items():
        goal.windows = []
    intent.decisions = {}
    intent.snapshot.config["max_gds_grid_cells"] = 1000
    allocation = allocate_antenna(intent)
    window, = allocation.windows
    assert (window['start_s'], window['end_s']) == (0., intent.snapshot.horizon_s)
    assert set(window['goal_ids']) == {goal.name for goal in intent.goals.get_items()}
