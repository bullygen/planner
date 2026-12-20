"""Калибровочные цепочки: настоящий GDS, контрактный TwinFixture, независимый L4 mask."""

from copy import deepcopy

import pytest

from planner.domain import DynamicConstraintFeedback, TwinRunResult, Violation, TimeWindow
from planner.plugins.science.data_products import CALIBRATION, table_product
from planner.domain.hierarchy import configuration_hash
from planner.domain.plans import edit_schedule, require_checked
from planner.errors import PlannerError
from planner.physics.astrometry.time import utc_time
from planner.plugins.scheduler.spacecraft.calibrations.options import calibration_options
from planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
from planner.plugins.scheduler.checker import check_schedule
from planner.plugins.science.spacecraft.spacecraft import SingleDishObservationEngine
from tests.fixtures.spacecraft import demo_intent


def program(*, optional=False):
    intent = demo_intent(exposure_s=20., scan_count=1)
    intent.snapshot.horizon_s = 60.
    intent.snapshot.config["orientation"]["reference_axis_body"] = [0., 0., 1.]
    source = intent.snapshot.config["sources"][0]
    cal = dict(source, source_id="cal", priority=1., roles=["flux"],
        measurements={"GP2": {"epoch_utc": intent.snapshot.epoch_utc, "evidence_ref": "synthetic-catalogue-test",
                             "flux_jy": 2., "compact_fraction": .9, "fractional_variability": .01}})
    request = {"role": "flux", "position": "after", "min_gap_s": 2., "max_gap_s": 5., "bands": ["GP2"],
               "max_separation_deg": 5., "minimum_flux_jy": {"GP2": 1.}, "minimum_compactness": .8,
               "max_fractional_variability": .1, "max_measurement_age_days": 30.}
    intent.goals.get_items()[0].parameters.update(flag_is_calibration_needed=True, calibration_request=request)
    intent.goals.get_items()[0].optional = optional
    contract = {"required_exposure_s": 10., "windows_s": [[24., 34.]], "roll_rad": 0.,
                "pointing_tolerance_rad": 1e-4, "partial_science_allowed": False,
                "instrument": {"name": "fixture", "provenance": {"synthetic": True}, "exclusive_resources": ["receiver"],
                               "bands": ["GP2"], "recording_streams": [], "additional_power_w": 20.}}
    intent.snapshot.config["calibration"] = {"catalogue": table_product(CALIBRATION, name="catalogue", sources=[cal]).to_dict(),
        "contracts": {"cal": contract}, "selection_order": ["omitted_priority", "slew_s"], "max_combinations": 10}
    return intent


def test_single_dish_calibrator_uses_observing_horizon_without_proposed_time():
    intent = program()
    for contract in intent.snapshot.config['calibration']['contracts'].values():
        contract.pop('windows_s')
    science = intent.goals.get_items()[0]
    options, _ = calibration_options(intent.snapshot, science)
    assert [row['goal'].target_id for row in options] == ['cal']
    assert options[0]['goal'].windows == []


class TwinFixture:
    """Только проверка I/O. Реальную механику подтверждает отдельный native tutorial."""

    def __init__(self, fail_calibration=False):
        self.fail_calibration = fail_calibration
        self.calls = []

    def simulate_nominal(self, plan, seed=42):
        self.calls.append(plan.clone())
        actions = sorted(plan.actions, key=lambda a: a.start_s)
        quaternion = actions[-1].parameters["target_quaternion_wxyz"] if actions else plan.snapshot.config["soap_payload"]["spacecraft"]["quaternion"]
        success = not (self.fail_calibration and any(a.kind == "calibration" for a in actions))
        return TwinRunResult(name="fixture", schedule=plan, success=success, executed_actions=actions if success else [],
            final_state={"quaternion_wxyz": quaternion, "angular_velocity_body_rad_s": [0., 0., 0.]},
            feedback=DynamicConstraintFeedback(name="feedback", violations=[] if success else
                [Violation(name="failed", code="FIXTURE_FAILURE", message="Тестовый отказ калибровки")]))


def test_auto_calibration_chain_survives_roundtrip_and_manual_recheck():
    intent = program()
    original = intent.to_dict()
    twin = TwinFixture()
    result = GdsScheduler(twin).plan(intent)
    require_checked(result)
    assert intent.to_dict() == original
    assert [(a.kind, a.start_s) for a in result.actions] == [("point", 2.), ("calibration", 24.)]
    assert len(twin.calls) >= 3 and result.diagnostics["calibration_selection"]["searched_all_assignments"]
    restored = type(result).from_dict(result.to_dict())
    require_checked(restored)
    altered = edit_schedule(restored, [{"action_id": result.actions[-1].name, "patch": {"start_s": 35.}}], name="late")
    checked = check_schedule(altered)
    assert checked.status == "INFEASIBLE" and any(v.code in {"0180_CALIBRATION_GAP", "0187_CALIBRATION_QUALITY_INVALID"} for v in checked.violations)
    altered.actions[-1].parameters["additional_power_w"] = 0.
    assert any(v.code == "0187_CALIBRATION_QUALITY_INVALID" for v in check_schedule(altered).violations)


def test_reused_calibrated_block_keeps_links_through_move_repair_and_l4():
    """Реальный GDS, fixture L3: повторное использование не теряет пару калибровки."""
    from planner.domain import BlockContract, Goals, ScheduleCandidate
    from planner.domain.hierarchy import block_violations, node_hash
    from planner.domain.plans import freeze_selection, insert_block, move_block

    twin = TwinFixture()
    scheduler = GdsScheduler(twin)
    intent = program()
    intent.snapshot.config["calibration"]["contracts"]["cal"]["windows_s"] = [[24., 45.]]
    source = scheduler.plan(intent)
    block = freeze_selection(source, [a.name for a in source.actions], name="calibrated-pair",
        contract=BlockContract(name="contract", validated_config_hashes=[configuration_hash(source.snapshot)]))
    original = block.to_dict()
    target = ScheduleCandidate(name="target", snapshot=source.snapshot.clone(), goals=Goals(name="empty"))
    placed = insert_block(target, block, 2., {}, name="placed", placement_id="first")
    assert not target.actions and not target.goals.get_items()
    assert placed.goals.get("first:point-0").parameters["calibration_goal_id"] == "first:calibration-for-point-0"
    assert placed.goals.get("first:calibration-for-point-0").parameters["calibrates_goal_id"] == "first:point-0"
    assert not block_violations(placed)
    moved = move_block(placed, "first", 7., {}, name="moved")
    restored = ScheduleCandidate.from_dict(moved.to_dict())
    repaired = scheduler.repair(restored, DynamicConstraintFeedback(name="repair"))
    require_checked(repaired)
    assert [a.to_dict() for a in repaired.actions] == [a.to_dict() for a in moved.actions]
    assert repaired.blocks[0].node.to_dict() == original == block.to_dict()
    assert node_hash(repaired.blocks[0].node) == node_hash(block)
    records = SingleDishObservationEngine().generate(twin.simulate_nominal(repaired)).records
    assert records[0]["calibration_executed"] and records[0]["science_completion"] == 1.
    # Возвращение старой ссылки — изменение защищённой записи, даже если времена верны.
    altered = repaired.clone()
    altered.actions[-1].parameters["calibrates_goal_id"] = "point-0"
    assert "0138_BLOCK_CONTENT_CHANGED" in {v.code for v in block_violations(altered)}

    # Явное соответствие уже имеющимся незапланированным целям не переписывает
    # их определения, а ссылки действий переводит в предоставленные ID.
    mapped_target = ScheduleCandidate(name="mapped-target", snapshot=source.snapshot.clone(), goals=placed.goals.clone())
    mapping = {g.name: "first:" + g.name for g in block.goals.get_items()}
    mapped = insert_block(mapped_target, block, 2., {}, name="mapped", goal_mapping=mapping)
    assert mapped.goals == mapped_target.goals
    require_checked(check_schedule(mapped, dynamics=True, twin=twin))


def test_optional_science_and_calibration_are_omitted_together_and_can_be_repaired():
    intent = program(optional=True)
    good = GdsScheduler(TwinFixture()).plan(intent)
    require_checked(good)
    assert good.goals.get("point-0").optional and good.goals.get("calibration-for-point-0").optional
    intent.initial_schedule = good
    copied = intent.clone().initial_schedule
    assert copied is not good and copied.to_dict() == good.to_dict()
    bad = GdsScheduler(TwinFixture(fail_calibration=True)).repair(copied, DynamicConstraintFeedback(name="failed"))
    require_checked(bad)
    assert not bad.actions
    assert bad.diagnostics["calibration_selection"]["attempts"][-1]["selected"]["point-0"] is None
    again = GdsScheduler(TwinFixture()).repair(bad, DynamicConstraintFeedback(name="recovered"))
    require_checked(again)
    assert any(a.kind == "calibration" for a in again.actions)


def test_explicit_omission_remains_a_user_decision_during_repair():
    source = program(optional=True)
    source.decisions["omit_goal_ids"] = ["point-0"]
    solver = GdsScheduler(TwinFixture())
    plan = solver.plan(source)
    require_checked(plan)
    assert not plan.actions and plan.repaired_decisions["omit_goal_ids"] == ["point-0"]
    repaired = solver.repair(plan, DynamicConstraintFeedback(name="unchanged"))
    require_checked(repaired)
    assert not repaired.actions and repaired.repaired_decisions["omit_goal_ids"] == ["point-0"]


def test_calibration_execution_gates_science_even_if_observation_itself_succeeded():
    twin = TwinFixture()
    plan = GdsScheduler(twin).plan(program())
    execution = twin.simulate_nominal(plan)
    engine = SingleDishObservationEngine()
    assert engine.generate(execution).records[0]["science_completion"] == 1.
    execution.executed_actions = [a for a in execution.executed_actions if a.kind != "calibration"]
    record = engine.generate(execution).records[0]
    assert record["science_completion"] == 0. and record["usable_fraction"] == 0.
    assert not record["calibration_executed"] and "calibration_not_executed" in record["quality_flags"]
    assert record["calibration_usable"] is False


def test_executed_calibration_with_lost_data_is_distinct_from_unexecuted():
    twin = TwinFixture()
    plan = GdsScheduler(twin).plan(program())
    calibration = next(a for a in plan.actions if a.kind == "calibration")
    from planner.plugins.twin.spacecraft.faults.failures import apply_failures
    apply_failures(plan, [{"type": "calibrator_unavailable", "source_ids": [calibration.target_id],
                          "start_s": calibration.start_s, "end_s": calibration.get_end_s()}])
    execution = twin.simulate_nominal(plan)
    record = SingleDishObservationEngine().generate(execution).records[0]
    assert record["calibration_executed"] is True and record["calibration_usable"] is False
    assert record["science_completion"] == 0. and record["usable_intervals_s"] == []
    assert "calibration_data_unavailable" in record["quality_flags"]
    assert "calibration_not_executed" not in record["quality_flags"]
    assert calibration.name in {a.name for a in execution.executed_actions}


def test_catalogue_age_and_calibration_links_are_checked_before_physical_calls():
    intent = program()
    contract = intent.snapshot.config["calibration"]["contracts"]["cal"]
    contract["windows_s"] = [[24., 34.]]
    intent.goals.get("point-0").parameters["calibration_request"]["max_measurement_age_days"] = 23. / 86400
    twin = TwinFixture()
    result = GdsScheduler(twin).plan(intent)
    assert result.status != "FEASIBLE" and not twin.calls
    assert result.diagnostics["calibration_selection"]["excluded"]["point-0"][0]["reasons"] == ["measurement_time_or_band"]
    for optional, reference in ((False, "missing"), (True, "missing"), (True, ["point-0"])):
        broken = program(optional=optional)
        broken.goals.get("point-0").parameters["calibration_goal_id"] = reference
        with pytest.raises(PlannerError, match="0181_CALIBRATION_ID_CONFLICT"):
            GdsScheduler(twin).plan(broken)
        assert not twin.calls


def test_local_repair_keeps_the_other_member_and_respects_maximum_gap():
    twin = TwinFixture()
    scheduler = GdsScheduler(twin)
    good = scheduler.plan(program())
    original = deepcopy(good.actions[0].to_dict())
    repaired = scheduler.repair(good, DynamicConstraintFeedback(name="local"), window_s=[22., 40.],
                                goal_ids=["calibration-for-point-0"])
    require_checked(repaired)
    assert repaired.actions[0].to_dict() == original
    assert repaired.actions[1].start_s <= 27.


def test_quality_limits_are_finite_and_measurement_age_uses_si_seconds():
    intent = program()
    goal = intent.goals.get("point-0")
    request = goal.parameters["calibration_request"]
    request["max_gap_s"] = 10 ** 400
    with pytest.raises(PlannerError, match="CALIBRATION_REQUEST_INVALID"):
        calibration_options(intent.snapshot, goal)
    request["max_gap_s"] = 5.
    request["max_measurement_age_days"] = float("nan")
    with pytest.raises(PlannerError, match="CALIBRATION_REQUIREMENTS_INVALID"):
        calibration_options(intent.snapshot, goal)
    assert (utc_time("2017-01-01T00:00:00Z") - utc_time("2016-12-31T23:59:59Z")).to_value("sec") == pytest.approx(2.)


def test_assignment_budget_does_not_claim_all_calibrators_were_examined():
    intent = program(optional=True)
    intent.snapshot.config["calibration"]["max_combinations"] = 1
    result = GdsScheduler(TwinFixture()).plan(intent)
    require_checked(result)
    receipt = result.diagnostics["calibration_selection"]
    assert receipt["combinations"] == 2 and len(receipt["attempts"]) == 1
    assert not receipt["searched_all_assignments"] and not receipt["global_optimum_proven"]


def test_maximum_gap_constrains_both_sides_of_a_local_window():
    from planner.plugins.scheduler.window import PlanningWindow
    intent = program()
    intent.snapshot.config["calibration"]["contracts"]["cal"]["windows_s"] = [[24., 50.]]
    intent.goals.get("point-0").parameters["calibration_request"]["max_gap_s"] = 8.
    scheduler = GdsScheduler(TwinFixture())
    plan = scheduler.plan(intent)
    plan.actions[-1].start_s = 30.
    plan = check_schedule(plan, dynamics=True, twin=TwinFixture())
    require_checked(plan)
    # Сохранённый calibrator t=30; science duration=20: end in [22,28].
    before = PlanningWindow.prepare(plan, 0., 30., goal_ids=["point-0"])
    assert before.boundary_limits_for(["point-0"]) == {"point-0": (2., 28.)}
    # Сохранённая science заканчивается t=22; cal duration=10: end <= 40.
    after = PlanningWindow.prepare(plan, 22., 60., goal_ids=["calibration-for-point-0"])
    assert after.boundary_limits_for(["calibration-for-point-0"]) == {"calibration-for-point-0": (24., 40.)}
    repaired = scheduler.repair(plan, DynamicConstraintFeedback(name="before"), window_s=[0., 30.], goal_ids=["point-0"])
    require_checked(repaired)
    assert repaired.actions[-1].to_dict() == plan.actions[-1].to_dict()


def test_campaign_continuation_preserves_calibrated_prefix_and_physical_configuration():
    from planner.plugins.outer.spacecraft.mission import allocate_mission
    from planner.plugins.scheduler.mission import refine_next_window
    intent = program()
    intent.snapshot.horizon_s = 90.
    second = intent.goals.get("point-0").clone()
    second.name = "point-1"
    second.windows = [TimeWindow(name="later", start_s=52., end_s=72.)]
    intent.goals.add(second)
    intent.snapshot.config["calibration"]["contracts"]["cal"]["windows_s"] = [[24., 34.], [74., 84.]]
    windows = [{"window_id": name, "mission_year": 1, "campaign_id": "test", "start_s": a, "end_s": b,
                "quantum_s": 1., "allowed_modes": ["point"]} for name, a, b in [("a", 0., 40.), ("b", 40., 90.)]]
    allocation = allocate_mission(intent, windows)
    twin = TwinFixture()
    scheduler = GdsScheduler(twin)
    first = refine_next_window(allocation, scheduler, twin)
    assert first.status == "PARTIAL"
    assert configuration_hash(first.schedule.snapshot) == configuration_hash(intent.snapshot)
    final = refine_next_window(allocation, scheduler, twin, progress=first)
    assert final.status == "REFINED"
    assert [(a.kind, a.start_s) for a in final.schedule.actions] == [("point", 2.), ("calibration", 24.), ("point", 52.), ("calibration", 74.)]
    assert all(a.locked for a in final.schedule.actions[:2])
