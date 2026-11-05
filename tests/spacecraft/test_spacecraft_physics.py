"""Состояние ресурсов, геодезический горизонт и честная Single Dish completion."""

import math

import erfa
import numpy as np
import pytest

from mission_planner.domain import Action, DynamicConstraintFeedback, ScheduleCandidate, TwinRunResult
from mission_planner.physics.astrometry.geometry import earth_matrix
from mission_planner.physics.spacecraft.orientation import virk_geometry
from mission_planner.plugins.science.spacecraft.spacecraft import SingleDishObservationEngine
from mission_planner.plugins.science.spacecraft.spacecraft import SingleDishScienceEngine
from mission_planner.plugins.twin.spacecraft.spacecraft_resources import spacecraft_resource_trace
from mission_planner.scenarios.spacecraft.spacecraft import demo_intent


def test_failed_downlink_does_not_free_storage_and_initial_critical_persists():
    """Отказ связи сохраняет bytes; последующий заряд не стирает начальный отказ."""
    source = demo_intent(exposure_s=3, scan_count=1)
    config = source.scenario.config["resources"]
    config["storage"]["initial_used_bytes"] = [1000.] * 7
    config["battery"]["initial_charge_ah"] = 5.
    action = Action(name="downlink", goal_id="downlink", kind="downlink", target_id="station", start_s=0., duration_s=3.,
                    parameters={"group_fractions": [1., 0., 0., 0., 0., 0., 0.], "channel_rates_bps": [8000.], "data_mode": "independent"})
    plan = ScheduleCandidate(name="resource-only", scenario=source.scenario, goals=source.goals, actions=[action])
    errors, _, successful = spacecraft_resource_trace(plan)
    _, _, failed = spacecraft_resource_trace(plan, failed_downlinks={"downlink"})
    assert successful["storage_used_bytes"][0] == 0
    assert failed["storage_used_bytes"][0] == 1000
    assert errors[0].code == "BATTERY_CRITICAL" and errors[0].time_range == [0., 0.]
    assert failed["thermal_status"] == "lumped_unconfirmed_inputs"


def test_virk_ground_horizon_uses_ellipsoid_normal():
    """Луч на 0.01° выше WGS84 горизонта, но ниже геоцентрического горизонта."""
    latitude, height = math.radians(45.), math.radians(.01)
    station = erfa.gd2gc(1, 0., latitude, 0.)
    up = np.array([math.cos(latitude), 0., math.sin(latitude)])
    north = np.array([-math.sin(latitude), 0., math.cos(latitude)])
    ray = math.cos(height) * north + math.sin(height) * up
    assert ray @ (station / np.linalg.norm(station)) < 0
    epoch = "2020-01-01T00:00:00Z"
    position = earth_matrix(epoch, 0., 0., 0., 0.).T @ (station + 1e8 * ray)
    config = {"mount_to_body_matrix": np.eye(3).tolist(), "az_limits_deg": [-360., 360.], "el_limits_deg": [-180., 180.],
              "ground_min_elevation_deg": 0., "beam_deg": 1., "attitude_knowledge_deg": .01, "rate_knowledge_deg_s": .01}
    result = virk_geometry([1., 0., 0., 0.], position, station, epoch, 0., (0., 0., 0.), config)
    assert result["radio_visible"]
    assert result["ground_elevation_deg"] == pytest.approx(.01, abs=1e-10)
    assert result["dynamic_status"] == "unknown_dynamic_margin"


def test_single_dish_uses_only_executed_actions_and_never_invents_snr():
    """Одна успешная из двух равновесных целей даёт completion 1/2, а не SNR."""
    source = demo_intent(exposure_s=3, scan_count=2)
    goal = source.goals.get_items()[0]
    action = Action(name=goal.name, goal_id=goal.name, kind=goal.kind, target_id=goal.target_id,
                    start_s=goal.windows[0].start_s, duration_s=goal.duration_s, parameters=goal.parameters)
    schedule = ScheduleCandidate(name="partial", scenario=source.scenario, goals=source.goals, actions=[action])
    twin = TwinRunResult(name="partial", schedule=schedule, success=False, executed_actions=[action],
                         feedback=DynamicConstraintFeedback(name="feedback"))
    data = SingleDishObservationEngine().generate(twin)
    science = SingleDishScienceEngine().infer(data)
    assert data.records[0]["predicted_snr"] is None
    assert science.fidelity == "proxy" and science.metrics["science_completion"] == .5
    assert science.metrics["fisher_information"] is None


def test_native_rollback_with_repeated_timestamps_rejects_probe_without_crashing(tmp_path):
    """Недостаточный slew может откатить native clock; такой prefix непригоден."""
    from mission_planner.plugins.scheduler.checker import check_schedule
    from mission_planner.plugins.twin.spacecraft.soap_twin import SoapTwin
    from mission_planner.ports.simulator import SimulationResult, SimulationStatus
    path = tmp_path / "ephemeris.txt"
    path.write_text("header:\n  variables:\n    - timestamp:\n    - coord_x:\n    - coord_y:\n    - coord_z:\n"
                    "    - quat_w:\n    - quat_x:\n    - quat_y:\n    - quat_z:\n#End of header\n"
                    "2020-01-01T00:00:00 1 2 3 1 0 0 0\n2020-01-01T00:00:00 1 2 3 1 0 0 0\n")
    class FailedProbe:
        def run_sequence(self, *args, **kwargs):
            return SimulationResult(ok=False, status=SimulationStatus.FAILED, run_id="rollback",
                                     artifacts={"ephemeris": str(path)})
    source = demo_intent(exposure_s=3., scan_count=1)
    goal = source.goals.get_items()[0]
    action = Action(name=goal.name, goal_id=goal.name, kind=goal.kind, target_id=goal.target_id,
                    start_s=2., duration_s=3., resources=goal.resources, parameters=goal.parameters)
    plan = check_schedule(ScheduleCandidate(name="probe", scenario=source.scenario, goals=source.goals, actions=[action]))
    result = SoapTwin(simulator=FailedProbe()).simulate_nominal(plan)
    assert not result.success and not result.executed_actions
    assert "SOAP_OUTPUT_INVALID" in {v.code for v in result.feedback.violations}
    assert any("timestamps are not strictly increasing" in str(v.observed) for v in result.feedback.violations)
