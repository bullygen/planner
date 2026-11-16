"""Контракт КРСДБ: causal service/calibration masks, prefix и перенос блоков.

Линейная telemetry fixture ниже проверяет делегирование L4, а не динамику КА.
Native исполнение отдельно проверяется tutorial 14.
"""

import pytest

from mission_planner.domain import Action, Goals, ScheduleCandidate, TwinRunResult, DynamicConstraintFeedback, PlanNode
from mission_planner.domain.plans import insert_block
from mission_planner.plugins.scheduler.checker import check_schedule
from mission_planner.plugins.science.svlbi import VisibilityObservationEngine
from mission_planner.plugins.twin.spacecraft.spacecraft_resources import spacecraft_resource_trace
from fixtures.interferometry import demo_intent
from mission_planner.plugins.scheduler.spacecraft.observation_sequence import execution_dependencies, sequence_violations


def plan(count=3):
    intent = demo_intent(scan_count=count)
    actions = [Action(name=g.name, goal_id=g.name, kind=g.kind, target_id=g.target_id,
        start_s=g.windows[0].start_s, duration_s=g.duration_s, resources=g.resources, parameters=g.parameters)
        for g in intent.goals.get_items()]
    return check_schedule(ScheduleCandidate(name="sequence", scenario=intent.scenario, goals=intent.goals, actions=actions))


def execution(schedule):
    scientific = 'delay_model' in schedule.scenario.config.get('science', {})
    grid = range(int(schedule.scenario.horizon_s) + 1) if scientific else (0., schedule.scenario.horizon_s)
    rows = [{"table": "ephemeris", "time_s": t, "coord_x": 100000. + t * .1, "coord_y": 200000., "coord_z": 50000.,
             "vel_x": .1, "vel_y": 0., "vel_z": 0.} for t in grid]
    return TwinRunResult(name="fixture", schedule=schedule, success=True, executed_actions=schedule.actions,
        telemetry=rows, telemetry_units={'time_s': 's', **{f'coord_{a}': 'km' for a in 'xyz'},
                                          **{f'vel_{a}': 'km/s' for a in 'xyz'}}, feedback=DynamicConstraintFeedback(name="fixture"))


def test_explicit_service_and_calibration_use_real_durations_and_recording_balance():
    schedule = plan(7)
    assert schedule.status == "FEASIBLE"
    assert [a.kind for a in schedule.actions[:8]] == ["service_scan", "science_scan"] * 3 + ["service_scan", "calibration_scan"]
    assert len([a for a in schedule.actions if a.kind == "service_scan"]) == 9
    _, _, resources = spacecraft_resource_trace(schedule)
    # Nine 10 s recordings at 2 GB/s; service contributes power but no bytes.
    assert sum(resources["storage_used_bytes"]) == pytest.approx(180e9)
    assert not sequence_violations(schedule)






def test_failed_support_removes_only_dependent_scans_and_l4_checks_station_calibration():
    schedule = plan(6)
    failed_service = schedule.actions[6]  # service before the first calibration
    active = [a for a in schedule.actions if a.name != failed_service.name]
    usable, errors = execution_dependencies(schedule, active)
    science = [a for a in usable if a.kind == "science_scan"]
    assert len(science) == 3 and all(a.parameters["scan_index"] >= 3 for a in science)
    assert {v.code for v in errors} == {"ACTION_DEPENDENCY_NOT_EXECUTED"}
    from interferometry.svlbi_cases import scientific_plan
    single = scientific_plan()
    observer = VisibilityObservationEngine()
    run = execution(single)
    full = observer.generate(run)
    assert len(full.records) == 18
    run.executed_actions = [a for a in run.executed_actions if a.name != single.actions[0].name]
    assert len(observer.generate(run).records) == 12
    run = execution(single)
    cal = single.actions[-1]
    for station in run.schedule.scenario.config["stations"]:
        station["unavailable"] = [[cal.start_s, cal.get_end_s()]]
    assert observer.generate(run).records == []


def test_nested_block_remaps_all_batch_service_and_triplet_links_atomically():
    source = plan()
    empty = source.clone()
    empty.actions, empty.goals, empty.scenario.config["constraints"] = [], Goals(name="empty"), []
    child = PlanNode(name="batch", level="block", actions=source.actions)
    parent = PlanNode(name="session", level="session", children=[child])
    placed = check_schedule(insert_block(empty, parent, 0., {}, name="placed", recheck=True))
    assert placed.status == "FEASIBLE"
    ids = {a.goal_id for a in placed.actions}
    for action in placed.actions:
        for key in ("batch_anchor_goal_id", "service_goal_id", "services_goal_id", "calibration_goal_id"):
            if key in action.parameters:
                assert action.parameters[key] in ids
        assert all(v in ids for v in action.parameters.get("calibrates_goal_ids", []))


