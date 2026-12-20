"""Контракт КРСДБ: causal service/calibration masks, prefix и перенос блоков.

Линейная модель эфемерид служит для проверки вызовов L4.
Динамику КА проверяет проект S01.
"""

import pytest

from planner.domain import Goals, PlanNode
from planner.domain.plans import insert_block
from planner.plugins.scheduler.checker import check_schedule
from planner.plugins.science.svlbi import VisibilityObservationEngine
from planner.plugins.twin.spacecraft.spacecraft_resources import spacecraft_resource_trace
from tests.fixtures.svlbi_cases import execution, sequence_plan as plan, scientific_plan
from planner.plugins.scheduler.spacecraft.observation_sequence import execution_dependencies, sequence_violations


def test_explicit_service_and_calibration_use_real_durations_and_recording_balance():
    schedule = plan(7)
    assert schedule.status == "FEASIBLE"
    assert [a.kind for a in schedule.actions[:8]] == ["service_scan", "science_scan"] * 3 + ["service_scan", "calibration_scan"]
    assert len(schedule.actions) == 18
    scans = [f"science-{i}" for i in range(7)]
    expected = [*scans[:3], "calibration-0", *scans[3:6], "calibration-1", scans[6]]
    for service, scan, key in zip(schedule.actions[::2], schedule.actions[1::2], expected, strict=True):
        assert scan.name == f"svlbi-batch:{key}"
        assert service.name == "service-for-" + scan.name and service.kind == "service_scan"
        assert service.get_end_s() == scan.start_s
    for index, position in enumerate((7, 15)):
        group = [f"svlbi-batch:science-{i}" for i in range(3 * index, 3 * index + 3)]
        assert schedule.actions[position].parameters["calibrates_goal_ids"] == group
        assert all(schedule.goals.get(g).parameters["calibration_goal_id"] == schedule.actions[position].name for g in group)
    assert "calibration_goal_id" not in schedule.actions[-1].parameters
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
    assert {v.code for v in errors} == {"0003_ACTION_DEPENDENCY_NOT_EXECUTED"}
    single = scientific_plan()
    observer = VisibilityObservationEngine()
    run = execution(single)
    full = observer.generate(run)
    assert len(full.records) == 18
    run.executed_actions = [a for a in run.executed_actions if a.name != single.actions[0].name]
    assert len(observer.generate(run).records) == 12
    run = execution(single)
    cal = single.actions[-1]
    for station in run.schedule.snapshot.config["stations"]:
        station["unavailable"] = [[cal.start_s, cal.get_end_s()]]
    assert observer.generate(run).records == []


def test_nested_block_remaps_all_batch_service_and_triplet_links_atomically():
    source = plan()
    empty = source.clone()
    empty.actions, empty.goals, empty.snapshot.config["constraints"] = [], Goals(name="empty"), []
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
