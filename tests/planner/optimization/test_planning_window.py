"""Локальная GDS сетка, абсолютное время, исходный prefix и проверка suffix."""

import pytest

from planner.domain import DynamicConstraintFeedback
from planner.domain.plans import advance_horizon, edit_schedule
from planner.errors import PlannerError
from planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
from tests.fixtures.antenna import demo_intent


def test_window_repair_uses_small_grid_and_preserves_past_and_suffix():
    solver = GdsScheduler()
    plan = solver.plan(demo_intent(scan_count=4))
    past = plan.actions[0].get_end_s()
    plan = advance_horizon(plan, past, name="rolling")
    original = {a.name: a.to_dict() for a in plan.actions if a.goal_id != "scan-1"}
    edited = edit_schedule(plan, [{"action_id": "scan-1", "patch": {"start_s": 215.}}], name="manual")
    edited.scenario.horizon_s = 365. * 86400.  # Календарный контекст не становится годовой GDS матрицей.
    edited.scenario.config["max_gds_grid_cells"] = 30
    with pytest.raises(PlannerError, match="COMPUTE_BUDGET"):
        solver.repair(edited, DynamicConstraintFeedback(name="feedback"))
    repaired = solver.repair(edited, DynamicConstraintFeedback(name="feedback"), window_s=[120., 240.])
    assert repaired.status == "FEASIBLE", repaired.to_dict()
    assert repaired.diagnostics["gds_grid_cells"] == 24
    assert repaired.diagnostics["search_window_s"] == [120., 240.]
    assert {a.name: a.to_dict() for a in repaired.actions if a.goal_id != "scan-1"} == original
    scan = next(a for a in repaired.actions if a.goal_id == "scan-1")
    assert 180 <= scan.start_s <= 195


def test_precedence_across_window_boundaries_is_a_hard_domain():
    solver = GdsScheduler()
    plan = solver.plan(demo_intent(scan_count=4))
    desired = 185.
    left_gap = desired - plan.actions[0].get_end_s()
    right_gap = plan.actions[2].start_s - desired - plan.actions[1].duration_s
    plan.scenario.config["constraints"] = [
        {"kind": "hard", "expression": {"kind": "precedence", "before": "scan-0", "after": "scan-1", "min_gap_s": left_gap}},
        {"kind": "hard", "expression": {"kind": "precedence", "before": "scan-1", "after": "scan-2", "min_gap_s": right_gap}},
    ]
    repaired = solver.repair(plan, DynamicConstraintFeedback(name="feedback"), window_s=[120., 240.])
    assert repaired.status == "FEASIBLE", repaired.to_dict()
    assert next(a.start_s for a in repaired.actions if a.goal_id == "scan-1") == 185.


def test_unselected_action_inside_window_keeps_its_full_record():
    solver = GdsScheduler()
    plan = solver.plan(demo_intent(scan_count=4))
    plan.actions[2].name = "manual-distinct-id"
    original = [a.to_dict() for a in plan.actions if a.goal_id != "scan-1"]
    repaired = solver.repair(plan, DynamicConstraintFeedback(name="feedback"), window_s=[120., 420.], goal_ids=["scan-1"])
    assert repaired.status == "FEASIBLE", repaired.to_dict()
    protected = [a for a in repaired.actions if a.goal_id != "scan-1"]
    assert [a.to_dict() for a in protected] == original
    for action in protected:
        action.parameters["edit"] = True
    assert [a.to_dict() for a in plan.actions if a.goal_id != "scan-1"] == original


def test_window_rejects_cut_actions_and_cannot_change_locked_selection():
    solver = GdsScheduler()
    plan = solver.plan(demo_intent(scan_count=2))
    with pytest.raises(PlannerError, match="PLANNING_WINDOW_CUTS_ACTION"):
        solver.repair(plan, DynamicConstraintFeedback(name="feedback"), window_s=[plan.actions[0].start_s + 5., 240.])
    plan.actions[0].locked = True
    with pytest.raises(PlannerError, match="LOCKED_PLAN"):
        solver.repair(plan, DynamicConstraintFeedback(name="feedback"), window_s=[0., 120.], goal_ids=["scan-0"])


def test_empty_optional_window_omits_goal_without_opening_the_whole_horizon():
    source = demo_intent(scan_count=2)
    source.goals.get("scan-1").optional = True
    source.scenario.config["past_until_s"] = 250.
    source.goals.get("scan-0").optional = True
    result = GdsScheduler(physical_checks=False).plan(source)
    assert result.status == "FEASIBLE" and not result.actions
    source.goals.get("scan-1").optional = False
    with pytest.raises(PlannerError, match="GOAL_WINDOW_EMPTY"):
        GdsScheduler(physical_checks=False).plan(source)


def test_local_repair_preserves_frozen_prefix_and_full_block_contract():
    from planner.domain import BlockContract
    from planner.domain.hierarchy import configuration_hash
    from planner.domain.plans import freeze_selection, insert_block
    from planner.plugins.scheduler.checker import check_schedule
    solver = GdsScheduler()
    source = solver.plan(demo_intent(scan_count=4))
    first = source.actions[0]
    contract = BlockContract(name="contract", validated_config_hashes=[configuration_hash(source.scenario)])
    block = freeze_selection(source, [first.name], name="frozen-first", contract=contract)
    target = source.clone()
    target.actions = target.actions[1:]
    placed = check_schedule(insert_block(target, block, first.start_s, {}, name="placed", placement_id="first",
                                         goal_mapping={first.goal_id: first.goal_id}), dynamics=True)
    assert placed.status == "FEASIBLE"
    repaired = solver.repair(placed, DynamicConstraintFeedback(name="feedback"), window_s=[120., 240.])
    assert repaired.status == "FEASIBLE", repaired.to_dict()
    assert repaired.blocks == placed.blocks
    assert next(a for a in repaired.actions if a.goal_id == first.goal_id) == next(a for a in placed.actions if a.goal_id == first.goal_id)
