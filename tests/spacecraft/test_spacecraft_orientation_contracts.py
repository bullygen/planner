"""Угловые пределы и маски L3 на 2–9 отсчётах; реальный SOAP не запускается."""

from copy import deepcopy
from datetime import timedelta
import math

import numpy as np
import pytest
from astropy.coordinates import CartesianRepresentation
from astropy import units as u
from scipy.spatial.transform import Rotation

from mission_planner.domain import Action, ScheduleCandidate
from mission_planner.errors import PlannerError
from mission_planner.physics.spacecraft.orientation import attitude_for_target
from mission_planner.physics.spacecraft.orientation import normalized
from mission_planner.physics.spacecraft.orientation import orientation_margins
from mission_planner.physics.spacecraft.orientation import orientation_margins_batch
from mission_planner.physics.spacecraft.orientation import validate_orientation_configuration
from mission_planner.plugins.scheduler.checker import check_schedule
from mission_planner.plugins.twin.spacecraft.spacecraft_geometry import geometry_trace
from mission_planner.plugins.twin.spacecraft.soap_twin import SoapTwin
from soap_adapter.outputs import parse_timestamp
from mission_planner.ports.simulator import SimulationResult, SimulationStatus
from mission_planner.scenarios.spacecraft.spacecraft import demo_intent


def angular_configuration():
    return {"frame": "geometric_ICRF", "ephemeris": "astropy_builtin",
            "telescope_axis_body": [1., 0., 0.], "max_anti_body_angle_deg": {"Sun": 180., "Earth": 80., "Moon": 80.},
            "shield_face_constraints": [{"name": "asymmetric-face", "normal_body": [0., 1., 0.],
                                         "body": "Sun", "minimum_incidence_angle_deg": 30.}], "safety_buffer_deg": 0.}


def test_roll_changes_asymmetric_shield_clearance_without_changing_target(monkeypatch):
    def body(name, *args, **kwargs):
        return CartesianRepresentation(([1e8, 1e8, 0.] if name == "sun" else [0., 0., 0.]) * u.m)
    monkeypatch.setattr("mission_planner.physics.spacecraft.orientation.get_body_barycentric", body)
    quaternions = [[1., 0., 0., 0.], [0., 1., 0., 0.]]
    config = angular_configuration()
    result = orientation_margins_batch(quaternions, [[1e8, 0., 0.]] * 2,
                                      "2026-01-01T00:00:00Z", [0., 1.], config, dut1_s=0.)
    assert result["shield_asymmetric-face_margin_deg"] == pytest.approx([-30., 150.])
    assert result["anti_earth_margin_deg"] == pytest.approx([80., 80.])
    assert result["anti_sun_margin_deg"] == pytest.approx([90., 90.])
    for i, quaternion in enumerate(quaternions):
        assert Rotation.from_quat(quaternion, scalar_first=True).apply([1., 0., 0.]) == pytest.approx([1., 0., 0.])
        scalar = orientation_margins(quaternion, [1e8, 0., 0.], "2026-01-01T00:00:00Z", float(i), config, dut1_s=0.)
        assert scalar == pytest.approx({key: values[i] for key, values in result.items()})


@pytest.mark.parametrize("mutation", ["nan_limit", "missing_body", "wrong_body", "duplicate_face", "negative_angle", "zero_normal", "bool_buffer"])
def test_invalid_angles_and_shield_configuration_cannot_erase_a_hard_predicate(mutation):
    config = angular_configuration()
    if mutation == "nan_limit": config["max_anti_body_angle_deg"]["Earth"] = math.nan
    elif mutation == "missing_body": del config["max_anti_body_angle_deg"]["Earth"]
    elif mutation == "wrong_body": config["shield_face_constraints"][0]["body"] = "unknown"
    elif mutation == "duplicate_face": config["shield_face_constraints"] *= 2
    elif mutation == "negative_angle": config["shield_face_constraints"][0]["minimum_incidence_angle_deg"] = -1.
    elif mutation == "zero_normal": config["shield_face_constraints"][0]["normal_body"] = [0., 0., 0.]
    else: config["safety_buffer_deg"] = True
    with pytest.raises(PlannerError, match="ORIENTATION_INPUT_INVALID"):
        validate_orientation_configuration(config)


def test_geometry_feedback_rejects_invalid_limits_and_empty_confirmed_shield():
    intent = demo_intent(exposure_s=2., scan_count=1)
    payload = intent.scenario.config["soap_payload"]["spacecraft"]
    row = {"time_s": 0., **dict(zip(("quat_" + a for a in "wxyz"), payload["quaternion"])),
           **dict(zip(("coord_" + a for a in "xyz"), payload["state_vector"][:3]))}
    plan = ScheduleCandidate(name="input-check", scenario=intent.scenario, goals=intent.goals)
    config = plan.scenario.config["orientation"]
    config["max_anti_body_angle_deg"]["Sun"] = math.nan
    assert {e.code for e in geometry_trace(plan, [dict(row)])} == {"ORIENTATION_INPUT_INVALID"}
    config["max_anti_body_angle_deg"]["Sun"] = 80.
    plan.scenario.sandbox = False
    config["provenance"]["shield_geometry_confirmed"] = True
    assert "SHIELD_GEOMETRY_UNCONFIRMED" in {e.code for e in geometry_trace(plan, [dict(row)])}
    config["shield_face_constraints"] = [{"name": "face", "normal_body": [0., 1., 0.], "body": "Sun", "minimum_incidence_angle_deg": 0.}]
    config["max_anti_body_angle_deg"]["Moon"] = 81.
    assert "ORIENTATION_INPUT_INVALID" in {e.code for e in geometry_trace(plan, [dict(row)])}


def test_direction_normalization_does_not_overflow_and_roll_is_finite():
    assert normalized([1e300, 0., 0.]) == pytest.approx([1., 0., 0.])
    assert normalized([1e-300, 0., 0.]) == pytest.approx([1., 0., 0.])
    for roll in (math.nan, math.inf, True):
        with pytest.raises(PlannerError, match="AXES_INVALID"):
            attitude_for_target([1., 0., 0.], [1., 0., 0.], [0., 1., 0.], roll)


@pytest.mark.parametrize("case,executed,code", [
    ("complete", True, None), ("gap", False, "SOAP_TRACE_INCOMPLETE"),
    ("wheel_at_start", False, "WHEEL_SATURATION"), ("wheel_at_end", False, "WHEEL_SATURATION"),
    ("wheel_before", True, "WHEEL_SATURATION"), ("bad_quaternion", False, "SOAP_OUTPUT_INVALID"),
])
def test_l3_requires_complete_native_trace_and_accounts_for_boundary_faults(tmp_path, case, executed, code):
    """Файлы содержат шесть секунд заданных данных, не результат физического прогона."""
    intent = demo_intent(exposure_s=2., scan_count=1)
    goal = intent.goals.get_items()[0]
    goal.parameters['critical'] = True
    action = Action(name=goal.name, goal_id=goal.name, kind=goal.kind, target_id=goal.target_id,
                    start_s=2., duration_s=2., resources=goal.resources, parameters=goal.parameters)
    plan = check_schedule(ScheduleCandidate(name="trace", scenario=intent.scenario, goals=intent.goals, actions=[action]))
    body = intent.scenario.config["soap_payload"]["spacecraft"]
    epoch = parse_timestamp(intent.scenario.epoch_utc)

    def table(name, columns, rows):
        path = tmp_path / (name + ".txt")
        path.write_text("header:\n  variables:\n" + "".join("    - " + column + ":\n" for column in ["timestamp", *columns])
                        + "#End of header\n" + "".join((epoch + timedelta(seconds=time)).isoformat()
                          + " " + " ".join(map(str, values)) + "\n" for time, values in rows))
        return str(path)

    ephemeris = []
    for t in range(7):
        if case == "gap" and t == 3: continue
        q = [0., 0., 0., 0.] if case == "bad_quaternion" and t == 1 else body["quaternion"]
        ephemeris.append((t, [*body["state_vector"][:3], *q]))
    wheels = []
    failed_at = {"wheel_at_start": 2, "wheel_at_end": 4, "wheel_before": 1}.get(case)
    for t in range(1, 7):
        wheels.append((t, [1000. if t == failed_at else 0., 0., 0., 0., 0., 0., 0.]))
    paths = {"ephemeris": table("ephemeris", [*("coord_" + a for a in "xyz"), *("quat_" + a for a in "wxyz")], ephemeris),
             "telemetry": table("telemetry", ["rw_1", "rw_2", "rw_3", "rw_4", "omega_x", "omega_y", "omega_z"], wheels)}

    class SavedTrace:
        def run_sequence(self, *args, **kwargs):
            return SimulationResult(ok=True, status=SimulationStatus.SUCCESS, run_id="synthetic-file-fixture", artifacts=paths)

    result = SoapTwin(simulator=SavedTrace()).simulate_nominal(plan)
    assert bool(result.executed_actions) is executed
    assert result.success is (case == "complete")
    if result.success:
        assert result.metrics['minimum_battery_charge_ah'] is not None
        assert result.metrics['maximum_wheel_momentum_fraction'] == 0.
        assert result.metric_units['minimum_battery_charge_ah'] == 'A h'
        assert result.provenance['execution_metrics']['scope'] == 'complete_successful_L3'
    else:
        counters = {'missed_locked_goals', 'missed_critical_goals', 'missed_locked_critical_goals'}
        assert all(value is None for key, value in result.metrics.items() if key not in counters)
    assert result.metrics['missed_critical_goals'] == int(not executed)
    assert result.provenance['label_sources']['execution']['missed_critical_goals']['producer'] == 'spacecraft.command_completion'
    if code: assert code in {v.code for v in result.feedback.violations}
