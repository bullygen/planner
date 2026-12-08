"""L2/L3 spacecraft и svlbi: восстановление после native импульса и запрет науки."""

import pytest

from planner.domain import Action, ScheduleCandidate, TimeWindow
from planner.plugins.scheduler.checker import check_schedule
from planner.plugins.twin.spacecraft.spacecraft_dump_feedback import dump_feedback
from tests.planner.fixtures.spacecraft import demo_intent
from planner.plugins.scheduler.spacecraft.propulsion_actions import dump_and_stabilize
from planner.plugins.scheduler.spacecraft.propulsion_actions import propulsion_sequence_violations


def plan(*, duration=70., metric="total", policy=None, window=True):
    """Одна пара; импульс задаётся далее только как тестовая native telemetry."""
    policy = {'offset_s': 70., 'slope_s_per_mm_s': 14.} if policy is None else policy
    source = demo_intent(exposure_s=3., scan_count=1)
    source.scenario.horizon_s = 21. + duration
    goals, constraints = dump_and_stabilize(name="recovery", window=TimeWindow(name="free", start_s=0., end_s=4000.) if window else None,
        dump_duration_s=20., stabilization_duration_s=duration, policy=policy, delta_v_measure=metric,
        target_quaternion_wxyz=source.scenario.config["soap_payload"]["spacecraft"]["quaternion"], pointing_tolerance_rad=.001,
        wheel_residual_limits_nms=[1e-6]*4, angular_rate_limit_rad_s=1e-5, dump_power_w=10., stabilization_power_w=5.)
    source.scenario.config["constraints"] = constraints
    actions = [Action(name=g.name, goal_id=g.name, kind=g.kind, target_id=g.target_id, resources=g.resources,
                      start_s=start, duration_s=g.duration_s, parameters=g.parameters)
               for start, g in zip([1., 21.], goals.get_items())]
    return ScheduleCandidate(name="recovery", scenario=source.scenario, goals=goals, actions=actions)


def telemetry(schedule):
    """Net Δv=0.5 mm/s, сумма модулей=1 mm/s; расход 1 g и остановленные роторы."""
    rows = []
    for t in [1., 21., schedule.scenario.horizon_s]:
        active = t >= 21.
        row = dict(table="telemetry", time_s=t, delta_v_x_m_s=-.0003 if active else 0.,
                   delta_v_y_m_s=.0004 if active else 0., delta_v_z_m_s=0.,
                   delta_v_total_m_s=.001 if active else 0., propellant_used_kg=.001 if active else 0.)
        row.update({f"rw_{i+1}": 0. if active else 1. for i in range(4)})
        row.update({"omega_" + axis: 0. for axis in "xyz"})
        rows.append(row)
    return rows


def test_native_delta_v_defines_time_and_measure_is_explicit():
    total, net = plan(metric="total"), plan(metric="net")
    assert check_schedule(total).status == "FEASIBLE"
    for schedule, required in [(total, 84.), (net, 77.)]:
        errors, durations, measurements = dump_feedback(schedule, telemetry(schedule))
        assert durations == {"recovery:stabilize": required}
        assert {v.code for v in errors} == {"1315_STABILIZATION_TOO_SHORT"}
        assert measurements[0]["propellant_used_kg"] == .001
        assert not measurements[0]["complete"]
    extended = plan(duration=84.)
    errors, _, measurements = dump_feedback(extended, telemetry(extended))
    assert not errors and measurements[0]["complete"]


def test_pessimistic_rule_is_3600_without_replacing_measured_impulse():
    schedule = plan(duration=3600., policy={'offset_s': 3600., 'slope_s_per_mm_s': 0.})
    errors, durations, measured = dump_feedback(schedule, telemetry(schedule))
    assert not errors and durations["recovery:stabilize"] == 3600.
    assert measured[0]["delta_v_for_policy_mm_s"] == 1.


@pytest.mark.parametrize("mutation,code", [
    ("missing_end", "0353_DUMP_TELEMETRY_MISSING"), ("inconsistent_impulse", "0353_DUMP_TELEMETRY_MISSING"),
    ("not_dumped", "0342_DUMP_NOT_COMPLETED"), ("moving", "1313_STABILIZATION_RATE"),
    ("missing_stabilization_end", "1314_STABILIZATION_TELEMETRY_MISSING")])
def test_bad_physical_state_cannot_confirm_recovery(mutation, code):
    schedule = plan(duration=84.)
    rows = telemetry(schedule)
    if mutation == "missing_end":
        rows.pop(1)
    elif mutation == "inconsistent_impulse":
        rows[1]["delta_v_total_m_s"] = 0.
    elif mutation == "not_dumped":
        rows[1]["rw_2"] = .1
    elif mutation == "moving":
        rows[-1]["omega_x"] = .01
    elif mutation == "missing_stabilization_end":
        rows.pop()
    errors, _, measured = dump_feedback(schedule, rows)
    assert code in {v.code for v in errors}
    assert not measured[0]["complete"]
    assert all(v.time_range[-1] == schedule.scenario.horizon_s for v in errors)


def test_pending_dump_is_allowed_only_at_exact_prefix_end():
    schedule = plan()
    schedule.actions = schedule.actions[:1]
    assert "0352_DUMP_STABILIZATION_REQUIRED" in {v.code for v in propulsion_sequence_violations(schedule, allow_pending=True)}
    schedule.scenario.horizon_s = 21.
    assert not propulsion_sequence_violations(schedule, allow_pending=True)
    assert "0352_DUMP_STABILIZATION_REQUIRED" in {v.code for v in propulsion_sequence_violations(schedule)}


@pytest.mark.parametrize("mutation,code", [("gap", "0350_DUMP_STABILIZATION_ORDER"),
    ("link", "0349_DUMP_STABILIZATION_LINK"), ("observe", "0347_DUMP_RESOURCE_CONTRACT"),
    ("renamed", "0341_DUMP_KIND_INVALID"), ("too_short", "0348_DUMP_STABILIZATION_DURATION")])
def test_manual_edit_cannot_bypass_sequence(mutation, code):
    schedule = plan()
    dump, stabilize = schedule.actions
    if mutation == "gap":
        stabilize.start_s += 1.
    elif mutation == "link":
        stabilize.parameters["dump_goal_id"] = "unrelated"
    elif mutation == "observe":
        stabilize.parameters["produces_observations"] = True
    elif mutation == "renamed":
        dump.kind = "unrelated"
    elif mutation == "too_short":
        stabilize.duration_s = 69.
    assert code in {v.code for v in propulsion_sequence_violations(schedule)}


def test_same_contract_applies_to_svlbi_and_not_antennaarray():
    schedule = plan()
    schedule.actions[1].duration_s = 69.
    schedule.scenario.scenario = "svlbi"
    assert "0348_DUMP_STABILIZATION_DURATION" in {v.code for v in propulsion_sequence_violations(schedule)}
    schedule.scenario.scenario = "antennaarray"
    assert not propulsion_sequence_violations(schedule)


def test_science_cannot_overlap_recovery_even_on_another_named_resource():
    schedule = plan()
    schedule.actions.append(Action(name="science", goal_id="science", kind="science_scan", target_id="s",
        start_s=22., duration_s=10., resources=["receiver"], parameters={"produces_observations": True}))
    assert "0345_DUMP_RECOVERY_WINDOW" in {v.code for v in propulsion_sequence_violations(schedule)}


@pytest.mark.parametrize("field,value", [("pointing_tolerance_rad", 1.), ("additional_power_w", 0.),
                                       ("pointing_at_end", True)])
def test_action_cannot_weaken_declared_recovery_requirements(field, value):
    from planner.domain.plans import edit_schedule
    schedule = plan()
    action = schedule.actions[1]
    schedule = edit_schedule(schedule, [{"action_id": action.name,
        "patch": {"parameters": dict(action.parameters, **{field: value})}}], name="weakened")
    assert "0338_DUMP_CONTRACT_CHANGED" in {v.code for v in propulsion_sequence_violations(schedule)}


def test_late_pointing_or_block_mask_rejects_science_after_recovery():
    from planner.plugins.twin.spacecraft.spacecraft_dump_feedback import confirm_recovery_execution
    schedule = plan(duration=84.)
    rows = telemetry(schedule)
    schedule.scenario.horizon_s = 140.
    before = Action(name="before", goal_id="before", kind="science", target_id="s", start_s=0., duration_s=1.,
                    parameters={"produces_observations": True})
    after = Action(name="after", goal_id="after", kind="science", target_id="s", start_s=110., duration_s=1.,
                   parameters={"produces_observations": True})
    schedule.actions.extend([before, after])
    _, _, measured = dump_feedback(schedule, rows)
    assert measured[0]["complete"]
    # Балансы пройдены, но поздняя проверка блока сняла стабилизацию.
    executed, errors = confirm_recovery_execution(schedule, [before, schedule.actions[0], after], measured)
    assert [a.name for a in executed] == ["before"]
    assert errors[0].code == "0344_DUMP_RECOVERY_NOT_CONFIRMED" and not measured[0]["complete"]
    # При подтверждении всей пары последующая экспозиция сохраняется.
    _, _, measured = dump_feedback(schedule, rows)
    executed, errors = confirm_recovery_execution(schedule, schedule.actions, measured)
    assert not errors and measured[0]["complete"] and after in executed


def test_frozen_pair_rebinds_both_links_when_moved():
    from planner.domain import BlockContract, Goals
    from planner.domain.hierarchy import configuration_hash
    from planner.domain.plans import freeze_selection, insert_block
    checked = check_schedule(plan(duration=84.))
    contract = BlockContract(name="recovery-contract", validated_config_hashes=[configuration_hash(checked.scenario)])
    node = freeze_selection(checked, [a.name for a in checked.actions], name="pair", contract=contract)
    destination = ScheduleCandidate(name="moved", scenario=checked.scenario.clone(), goals=Goals(name="empty"), actions=[])
    destination.scenario.horizon_s = 200.
    moved = insert_block(destination, node, 10., {}, name="with-pair", recheck=True)
    dump, stabilization = sorted(moved.actions, key=lambda a: a.start_s)
    assert dump.parameters["stabilization_goal_id"] == stabilization.goal_id
    assert stabilization.parameters["dump_goal_id"] == dump.goal_id
    assert stabilization.start_s == dump.get_end_s()
    assert not propulsion_sequence_violations(moved)


def test_free_recovery_pair_keeps_its_physical_adjacency():
    schedule = plan(window=False)
    assert all(not goal.windows for goal in schedule.goals.get_items())
    rule, = schedule.scenario.config['constraints']
    assert rule['expression'] == dict(kind='precedence', before='recovery:dump', after='recovery:stabilize',
                                       min_gap_s=0., max_gap_s=0.)
