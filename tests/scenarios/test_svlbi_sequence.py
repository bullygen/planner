"""Контракт КРСДБ: causal service/calibration masks, prefix и перенос блоков.

Линейная telemetry fixture ниже проверяет делегирование L4, а не динамику КА.
Native исполнение отдельно проверяется tutorial 14.
"""

import pytest

from mission_planner.domain import Action, Goals, ScheduleCandidate, TwinRunResult, DynamicConstraintFeedback, PlanNode
from mission_planner.domain.plans import insert_block
from mission_planner.errors import PlannerError
from mission_planner.plugins.scheduler.checker import check_schedule
from mission_planner.plugins.science.svlbi import VisibilityObservationEngine
from mission_planner.plugins.twin.spacecraft.spacecraft_resources import spacecraft_resource_trace
from mission_planner.scenarios.svlbi import demo_intent, scan_batch
from mission_planner.scenarios.svlbi_sequence import execution_dependencies, sequence_violations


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


@pytest.mark.parametrize("mutation,code", [
    ("delete_service", "SVLBI_SERVICE_REQUIRED"), ("short_service", "SVLBI_SERVICE_INVALID"),
    ("service_gap", "SVLBI_SERVICE_REQUIRED"), ("delete_calibration", "SVLBI_CALIBRATION_LINK"),
    ("short_scan", "SVLBI_SCAN_DURATION"), ("wrong_triplet", "SVLBI_CALIBRATION_LINK"),
    ("wrong_anchor", "SVLBI_BATCH_MISSING"), ("forged_link", "SVLBI_LINK_CHANGED"),
])
def test_manual_changes_cannot_silently_break_chain(mutation, code):
    schedule = plan()
    service, scan, calibration = schedule.actions[0], schedule.actions[1], schedule.actions[-1]
    if mutation == "delete_service":
        schedule.actions = schedule.actions[1:]
    elif mutation == "short_service":
        service.duration_s = .5
    elif mutation == "service_gap":
        scan.start_s += 1
    elif mutation == "delete_calibration":
        schedule.actions = schedule.actions[:-2]
    elif mutation == "short_scan":
        scan.duration_s = 9
    elif mutation == "wrong_triplet":
        calibration.parameters["calibrates_goal_ids"] = ["another"] * 3
        schedule.goals.get(calibration.goal_id).parameters = calibration.parameters
    elif mutation == "wrong_anchor":
        scan.parameters["batch_anchor_goal_id"] = []
        schedule.goals.get(scan.goal_id).parameters = scan.parameters
    else:
        scan.parameters["calibration_goal_id"] = "forged"
    assert code in {v.code for v in check_schedule(schedule).violations}


def test_prefix_waits_for_future_calibration_but_cannot_skip_it_before_fourth_scan():
    schedule = plan(6)
    schedule.actions = schedule.actions[:6]
    schedule.goals = Goals(name="prefix", items={a.goal_id: schedule.goals.get(a.goal_id) for a in schedule.actions})
    assert not sequence_violations(schedule, allow_pending=True)
    assert sequence_violations(schedule)
    schedule = plan(6)
    # Fourth service/science without preceding calibration of the first triple.
    schedule.actions = schedule.actions[:6] + schedule.actions[8:10]
    assert sequence_violations(schedule, allow_pending=True)


def test_failed_support_removes_only_dependent_scans_and_l4_checks_station_calibration():
    schedule = plan(6)
    failed_service = schedule.actions[6]  # service before the first calibration
    active = [a for a in schedule.actions if a.name != failed_service.name]
    usable, errors = execution_dependencies(schedule, active)
    science = [a for a in usable if a.kind == "science_scan"]
    assert len(science) == 3 and all(a.parameters["scan_index"] >= 3 for a in science)
    assert {v.code for v in errors} == {"SVLBI_SERVICE_NOT_EXECUTED", "SVLBI_CALIBRATION_NOT_EXECUTED"}
    from scenarios.svlbi_cases import scientific_plan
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


@pytest.mark.parametrize("value", [float("nan"), float("inf"), True, -1])
def test_batch_rejects_nonfinite_or_invalid_intervals(value):
    intent = demo_intent(scan_count=1)
    parameters = intent.goals.get_items()[1].parameters
    with pytest.raises(PlannerError, match="SCAN_BATCH_INVALID"):
        scan_batch("science", "cal", scan_count=3, scan_duration_s=10., service_s=value,
            calibration_duration_s=10., window_start_s=0., window_end_s=100., bands=["GP3"],
            routine_parameters=parameters, calibration_parameters=parameters, service_parameters={"additional_power_w": 20.})
