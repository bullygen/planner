"""Иерархический КРСДБ GDS: native динамику не заменяет протокольный twin."""

from copy import deepcopy

import pytest

from mission_planner.domain import DynamicConstraintFeedback, MissionProgress, PlanNode, TimeWindow, TwinRunResult
from mission_planner.domain.goal_references import rebind_goal_parameters
from mission_planner.domain.hierarchy import flatten_node, validate_node
from mission_planner.domain.plans import require_checked
from mission_planner.errors import PlannerError
from mission_planner.plugins.outer.svlbi import allocate_session
from mission_planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
from mission_planner.plugins.scheduler.mission import refine_next_window
from mission_planner.plugins.scheduler.svlbi_windows import SvlbiWindowScheduler
from mission_planner.scenarios.svlbi import catalogue_demo_intent, demo_resources


class TwinFixture:
    """Успешные protocol masks, фиксация временных осей; не физическая модель."""

    def __init__(self):
        self.calls = []

    def simulate_nominal(self, plan, seed=42):
        self.calls.append((plan.scenario.epoch_utc, plan.scenario.horizon_s, [a.goal_id for a in plan.actions]))
        ordered = sorted(plan.actions, key=lambda a: a.start_s)
        quaternion = ordered[-1].parameters["target_quaternion_wxyz"] if ordered else plan.scenario.config["soap_payload"]["spacecraft"]["quaternion"]
        return TwinRunResult(name="protocol", schedule=plan.clone(), success=True, executed_actions=ordered,
            final_state={"quaternion_wxyz": quaternion, "angular_velocity_body_rad_s": [0., 0., 0.]},
            feedback=DynamicConstraintFeedback(name="protocol"))


def session():
    source = catalogue_demo_intent()
    config = source.scenario.config
    source.scenario.horizon_s = 259200.
    for station in config['stations']:
        station['availability'] = [[0., source.scenario.horizon_s]]
    source.scenario.profile.scheduler = "svlbi_windows"
    config["soap_payload"]["simulation"]["interval"] = 259200.
    config["resources"] = demo_resources(259200.)
    original = list(source.goals.get_items())
    mapping = {g.name: "second-" + g.name for g in original}
    offset = 86430.
    for goal in original:
        copied = goal.clone()
        copied.name = mapping[goal.name]
        copied.parameters = rebind_goal_parameters(copied.parameters, mapping, source.scenario)
        copied.windows = [TimeWindow(name=w.name, start_s=w.start_s + offset, end_s=w.end_s + offset)
                          for w in copied.windows]
        source.goals.add(copied)
    for constraint in list(config["constraints"]):
        rule = deepcopy(constraint)
        rule["name"] = "second-" + rule["name"]
        for key in ("before", "after"):
            rule["expression"][key] = mapping[rule["expression"][key]]
        config["constraints"].append(rule)
    for contract in config["svlbi_calibration"]["contracts"].values():
        contract["windows_s"].append([38. + offset, 178. + offset])
    config["session_windows"] = [
        {"window_id": "first", "start_s": 0., "end_s": 180., "quantum_s": 1., "goal_ids": [g.name for g in original]},
        {"window_id": "second", "start_s": 86400., "end_s": 86610., "quantum_s": 1., "goal_ids": list(mapping.values())},
        {"window_id": "final-idle", "start_s": 86610., "end_s": 259200., "quantum_s": 1., "goal_ids": []}]
    return source


def test_session_uses_local_matrices_full_prefix_and_serializable_hierarchy():
    intent = session()
    before = intent.to_dict()
    twin = TwinFixture()
    result = SvlbiWindowScheduler(twin).plan(intent)
    require_checked(result)
    assert intent.to_dict() == before
    report = result.diagnostics["session_windows"]
    assert report["status"] == "REFINED" and report["validated_until_s"] == 259200.
    assert len(report["history"]) == 3 and report["max_gds_grid_cells"] <= 210 * 8
    assert {epoch for epoch, _, _ in twin.calls} == {intent.scenario.epoch_utc}
    assert twin.calls[-1][1] == 259200.
    science = [a for a in result.actions if a.kind == "science_scan"]
    assert len(science) == 6
    tree = PlanNode.from_dict(result.diagnostics["session_hierarchy"])
    validate_node(tree)
    assert tree.level == "session" and all(n.level == "block" and n.mode == "FROZEN" for n in tree.children)
    flattened = {a.goal_id: (a.start_s, a.duration_s) for a in flatten_node(tree)}
    assert flattened == {a.goal_id: (a.start_s, a.duration_s) for a in result.actions}
    tree.children[0].children[0].actions[0].duration_s += 1.
    with pytest.raises(PlannerError, match="FROZEN_BLOCK_CHANGED"):
        validate_node(tree)


def test_session_can_resume_persisted_progress_without_resetting_first_window():
    intent = session()
    allocation = allocate_session(intent, intent.scenario.config["session_windows"])
    twin = TwinFixture(); scheduler = GdsScheduler(twin)
    progress = refine_next_window(allocation, scheduler, twin)
    assert progress.status == "PARTIAL"
    first = [(a.goal_id, a.start_s, a.duration_s, a.parameters) for a in progress.schedule.actions]
    progress = MissionProgress.from_dict(progress.to_dict())
    progress = refine_next_window(allocation, scheduler, twin, progress=progress)
    assert progress.status == "PARTIAL"
    assert first == [(a.goal_id, a.start_s, a.duration_s, a.parameters) for a in progress.schedule.actions if a.start_s < 180.]
    assert all(a.locked for a in progress.schedule.actions if a.start_s < 180.)
    progress = refine_next_window(allocation, scheduler, twin, progress=progress)
    require_checked(progress.schedule)
    assert progress.status == "REFINED" and progress.schedule.scenario.horizon_s == 259200.


@pytest.mark.parametrize("mutation", ["split_batch", "missing_goal", "duplicate_goal", "missing_tail", "overlap", "off_grid"])
def test_session_rejects_invalid_window_program(mutation):
    intent = session(); windows = intent.scenario.config["session_windows"]
    if mutation == "split_batch":
        windows[1]["goal_ids"].append(windows[0]["goal_ids"].pop())
    elif mutation == "missing_goal":
        windows[0]["goal_ids"].pop()
    elif mutation == "duplicate_goal":
        windows[1]["goal_ids"].append(windows[0]["goal_ids"][0])
    elif mutation == "missing_tail":
        windows.pop()
    elif mutation == "overlap":
        windows[1]["start_s"] = 179.
    else:
        windows[1]["quantum_s"] = 1.5
    with pytest.raises(PlannerError, match="SVLBI_SESSION_INVALID"):
        allocate_session(intent, windows)
