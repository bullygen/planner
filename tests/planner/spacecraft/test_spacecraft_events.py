"""Событийные контракты с реальным GDS; ReplayFixture не моделирует физику КА."""

from copy import deepcopy
from datetime import datetime, timedelta

import pytest

from planner import MissionPlanner
from planner.runtime.registry import default_registry, engine_spec
from planner.domain import (Action, BlockContract, DynamicConstraintFeedback, Goals, MissionProject,
                                   ScheduleCandidate, TimeWindow, TwinRunResult)
from planner.domain.hierarchy import configuration_hash, node_hash
from planner.domain.plans import freeze_selection, insert_block, require_checked
from planner.errors import PlannerError
from planner.plugins.scheduler.checker import check_schedule
from planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
from tests.planner.fixtures.spacecraft import demo_intent
from planner.plugins.scheduler.spacecraft.spacecraft_events import prepare_target_event
from planner.plugins.scheduler.spacecraft.spacecraft_events import repair_target_event
from planner.plugins.scheduler.spacecraft.spacecraft_mission import observation_goal


class ReplayFixture:
    """Известные отсчёты и подтверждение действий только для теста контрактов."""

    SCENARIOS = ("spacecraft",)

    def __init__(self):
        self.calls = []
        self.spec = engine_spec(type(self), "twin", "soap")

    def simulate_nominal(self, plan, seed):
        self.calls.append(plan.clone())
        ordered = sorted(plan.actions, key=lambda a: a.start_s)
        quat = ordered[-1].parameters["target_quaternion_wxyz"] if ordered else plan.scenario.config["soap_payload"]["spacecraft"]["quaternion"]
        return TwinRunResult(name="fixture", schedule=plan, success=True, executed_actions=[a.clone() for a in plan.actions],
            telemetry=[{"time_s": 600., "table": "fixture", "test_state": 7., "battery_reserve_margin_ah": 10.}],
            telemetry_units={'time_s': 's', 'test_state': '1', 'battery_reserve_margin_ah': 'A h'},
            final_state={"quaternion_wxyz": quat, "angular_velocity_body_rad_s": [0., 0., 0.]},
            feedback=DynamicConstraintFeedback(name="feedback"))


@pytest.fixture
def context():
    scenario = demo_intent(exposure_s=1200., scan_count=1).scenario
    scenario.horizon_s, scenario.time_quantum_s = 4200., 60.
    scenario.config["transition"].update(duration_grid_s=[60.], max_native_evaluations=100)
    scenario.config["gds"].update(iterations=10, repair_steps=10)
    source = deepcopy(scenario.config["sources"][0])
    source.update(mode="point", scientific_value=1., urgency=0., priority=1., low_priority_too=False)
    orientation = {"telescope_axis_body": [1., 0., 0.], "reference_axis_body": [0., 0., 1.]}
    contract = {"roll_rad": 0., "pointing_tolerance_rad": 1e-4, "partial_science_allowed": False,
        "instrument": {"name": "fixture", "provenance": {"synthetic": True}, "exclusive_resources": ["receiver"],
                       "additional_power_w": 1., "bands": [], "recording_streams": []}}
    scenario.config["sources"] = [source]
    goal = observation_goal(source, duration_s=1200., windows=[TimeWindow(name="w", start_s=0., end_s=4200.)],
                            contract=contract, orientation=orientation, time_quantum_s=60.)
    goals = Goals(name="goals"); goals.add(goal)
    action = Action(name=goal.name, goal_id=goal.name, target_id=goal.target_id, kind=goal.kind,
                    start_s=0., duration_s=1200., parameters=goal.parameters, resources=goal.resources)
    twin = ReplayFixture()
    plan = check_schedule(ScheduleCandidate(name="parent", scenario=scenario, goals=goals, actions=[action]),
                          dynamics=True, spacecraft_twin=twin)
    block = freeze_selection(plan, [action.name], name="frozen", contract=BlockContract(
        name="contract", validated_config_hashes=[configuration_hash(scenario)]))
    plan = insert_block(ScheduleCandidate(name="empty", scenario=scenario, goals=Goals(name="goals")),
                        block, 0., {}, name="frozen-parent")
    future = goal.clone(); future.name = "fixed-future"
    future.windows = [TimeWindow(name="w", start_s=3000., end_s=4200.)]
    plan.goals.add(future)
    future_action = action.clone(); future_action.name = future_action.goal_id = future.name
    future_action.start_s = 3000.
    plan.actions.append(future_action)
    plan = check_schedule(plan, dynamics=True, spacecraft_twin=twin)
    require_checked(plan)
    new = source | {"source_id": "transient", "low_priority_too": True, "priority": .1}
    timestamp = datetime.fromisoformat(scenario.epoch_utc.replace("Z", "+00:00")) + timedelta(seconds=600.)
    event = {"type": "add_target_of_opportunity", "at_utc": timestamp.isoformat(),
             "target": {"source": new, "duration_s": 1200., "windows_s": [[1260., 3000.]],
                        "contract": contract, "orientation": orientation, "optional": True}}
    return plan, event, twin


def test_new_transient_needs_no_proposed_observation_start(context):
    parent, event, _ = context
    del event['target']['windows_s']
    draft, receipt = prepare_target_event(parent, event, window_s=[1260., 3000.])
    assert draft.goals.get(receipt['target_goal_id']).windows == []
    assert receipt['at_s'] == 600.


def test_event_replays_frozen_prefix_preserves_future_and_renews_configuration(context):
    parent, event, twin = context
    original = parent.to_dict()
    draft, receipt = prepare_target_event(parent, event, window_s=[1260., 3000.])
    assert receipt["state_samples"] == parent.state_trace and draft.status == "DRAFT"
    assert draft.scenario.config["past_until_s"] == 600.
    result = repair_target_event(draft, receipt, GdsScheduler(spacecraft_twin=twin))
    require_checked(result)
    assert result.diagnostics["mission_event"]["outcome"] == "scheduled"
    assert parent.to_dict() == original
    assert result.blocks[0].node.to_dict() == parent.blocks[0].node.to_dict()
    assert result.blocks[0].configuration_revalidation["configuration_hash"] == configuration_hash(result.scenario)
    assert node_hash(result.blocks[0].node) == node_hash(parent.blocks[0].node)
    assert [a.to_dict() for a in result.actions if a.name in {x.name for x in parent.actions}] == [a.to_dict() for a in parent.actions]
    assert any(p.actions and p.actions[0].name == parent.actions[0].name and p.scenario.horizon_s < 4200 for p in twin.calls)
    assert check_schedule(result).status == "FEASIBLE"
    repeated = check_schedule(result, dynamics=True, spacecraft_twin=twin, revalidate_block_configuration=True)
    assert repeated.blocks[0].configuration_revalidation == result.blocks[0].configuration_revalidation
    tampered = result.clone(); tampered.scenario.config["sources"][-1]["ra_rad"] += .01
    assert "0219_CONFIG_HASH_MISMATCH" in {v.code for v in check_schedule(tampered).violations}
    # Без физического pass новый config receipt не возникает.
    structural = check_schedule(draft, revalidate_block_configuration=True)
    assert not structural.blocks[0].configuration_revalidation


def test_event_requires_exact_state_and_does_not_cut_active_actions(context):
    parent, event, _ = context
    bad = deepcopy(event)
    bad["at_utc"] = (datetime.fromisoformat(event["at_utc"]) + timedelta(seconds=1)).isoformat()
    with pytest.raises(PlannerError, match="EVENT_STATE_UNAVAILABLE"):
        prepare_target_event(parent, bad, window_s=[1260., 3000.])
    with pytest.raises(PlannerError, match="PLANNING_WINDOW_CUTS_ACTION"):
        prepare_target_event(parent, event, window_s=[600., 3000.])
    bad = deepcopy(event); bad["target"]["source"]["source_id"] = parent.scenario.config["sources"][0]["source_id"]
    with pytest.raises(PlannerError, match="MISSION_EVENT_SOURCE_CONFLICT"):
        prepare_target_event(parent, bad, window_s=[1260., 3000.])


def test_msb_event_reports_optional_skip_and_journals_request(context):
    parent, event, twin = context
    event["target"]["windows_s"] = [[3000., 4200.]]  # вне выбранного окна, занято будущим
    registry = default_registry()
    registry.engines[("scheduler", "gds")] = GdsScheduler(spacecraft_twin=twin)
    project = MissionProject(name="events"); project.add_item(parent)
    planner = MissionPlanner(project, registry=registry)
    result = planner.run_task(parent, event=event, window_s=[1260., 3000.], task='add_target_of_opportunity')
    require_checked(result)
    receipt = result.diagnostics["mission_event"]
    assert receipt["outcome"] == "skipped" and receipt["pareto_status"] == "not_requested"
    assert len(planner.journal.entries) and len(result.goals.get_items()) == len(parent.goals.get_items()) + 1
    assert 'add_target_of_opportunity' in planner.registry.describe_tasks()
    assert 'add_target_of_opportunity' not in planner.describe_operations()


def test_event_pareto_evaluates_only_local_future_and_keeps_past(context, tmp_path):
    parent, event, twin = context
    registry = default_registry()
    registry.engines[("scheduler", "gds")] = GdsScheduler(spacecraft_twin=twin)
    registry.engines[("twin", "soap")] = twin
    project = MissionProject(name="pareto-events"); project.add_item(parent)
    planner = MissionPlanner(project, registry=registry, run_directory=tmp_path)
    result = planner.run_task(parent, event=event, window_s=[1260., 3000.],
        pareto={"trigger": "always", "generations": 1, "population": 4,
                "variables": [{"kind": "preferred_start", "goal_id": "observe-transient", "bounds": [1260., 1800.]}]}, task='add_target_of_opportunity')
    receipt = result.diagnostics["mission_event"]
    assert receipt["pareto_status"] == "computed"
    optimization = project.get_item(receipt["optimization_ref"])
    assert optimization.__class__.__name__ == "OptimizationResult"
    evaluations = [x for x in project.get_items() if x.__class__.__name__ == "PlanEvaluation"]
    assert evaluations and all(e.feasible and e.objectives for e in evaluations)
    assert len({next(a.start_s for a in e.schedule.actions if a.goal_id == "observe-transient") for e in evaluations}) > 1
    for evaluation in evaluations:
        assert evaluation.schedule.actions[0].to_dict() == parent.actions[0].to_dict()
        assert next(a for a in evaluation.schedule.actions if a.name == "fixed-future").to_dict() == parent.actions[-1].to_dict()


def test_event_l1_can_change_a_previously_scheduled_future_observation(context, tmp_path):
    parent, event, twin = context
    parent.goals.get('fixed-future').windows = [TimeWindow(name='available', start_s=1260., end_s=4200.)]
    parent = check_schedule(parent, dynamics=True, spacecraft_twin=twin, revalidate_block_configuration=True)
    registry = default_registry()
    registry.engines['scheduler','gds'] = GdsScheduler(spacecraft_twin=twin)
    registry.engines['twin','soap'] = twin
    project = MissionProject(name='future-observation-times')
    project.add_item(parent)
    planner = MissionPlanner(project, registry=registry, run_directory=tmp_path)
    planner.run_task(parent, event=event, window_s=[1260., 4200.], goal_ids=['fixed-future'],
        pareto={'trigger':'always', 'generations':1, 'population':4,
            'variables':[{'kind':'preferred_start','goal_id':'fixed-future','bounds':[1260., 3000.]}]},
        task='add_target_of_opportunity')
    evaluations = [v for v in project.get_items() if v.__class__.__name__ == 'PlanEvaluation']
    starts = {a.start_s for v in evaluations for a in v.schedule.actions if a.goal_id == 'fixed-future'}
    assert len(starts) > 1
    assert parent.actions[-1].start_s == 3000.
