"""Приём использует существующий привод между научными сканами без сброса состояния."""

import numpy as np
import pytest

from antenna.receiver_cases import receiver_plan
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import MissionProject
from mission_planner.errors import PlannerError
from mission_planner.physics.antenna import antenna
from mission_planner.physics.astrometry import moving_target
from mission_planner.plugins.twin.antenna.antennaarray import AntennaTwin
from mission_planner.plugins.science.astrometry.trajectories import trajectory_product


def geometry(monkeypatch):
    monkeypatch.setattr(antenna, "az_el", lambda *args: (4.0, 1.0))
    monkeypatch.setattr(moving_target, "earth_matrix", lambda *args: np.eye(3))


def test_observe_receive_observe_preserves_one_station_history(monkeypatch):
    geometry(monkeypatch)
    plan, trajectory = receiver_plan()
    result = AntennaTwin().with_inputs({"spacecraft": trajectory}).simulate_nominal(plan)
    assert result.success, [v.to_dict() for v in result.feedback.violations]
    rows = [row for row in result.telemetry if row["station_id"] == "a"]
    assert [row["action_id"] for row in rows] == ["before", "contact", "after"]
    assert rows[1]["entry_state"]["ready_s"] == rows[0]["end_s"] == 6.0
    assert rows[2]["entry_state"]["ready_s"] == rows[1]["end_s"] == 17.0
    assert len(result.final_state) == 3
    assert result.final_state["a"]["az_deg"] == pytest.approx(4.0)
    from mission_planner.plugins.twin.antenna.antenna_state import forecast_state_reader

    read = forecast_state_reader(plan, result.telemetry, trajectories={"spacecraft": trajectory})
    assert read(16.0)["states"]["a"]["active_scan_id"] == "contact"
    assert read(26.0)["states"]["a"]["az_deg"] == pytest.approx(4.0)
    with pytest.raises(PlannerError, match="TRACKING_DIRECTION_REQUIRED"):
        forecast_state_reader(plan, result.telemetry)(16.0)


def test_runtime_reference_works_through_normal_simulate(monkeypatch):
    geometry(monkeypatch)
    plan, trajectory = receiver_plan()
    project = MissionProject(name="input-reference")
    project.add_item(trajectory_product("track", trajectory))
    planner = MissionPlanner(project)
    result = planner.simulate(plan, inputs={"spacecraft": "track"})
    assert result.success
    assert result.provenance["runtime_inputs"]["spacecraft"]["object_name"] == "track"


def test_missing_trajectory_is_not_replaced_by_a_fixed_sky_direction():
    plan, _ = receiver_plan()
    with pytest.raises(PlannerError, match="TARGET_INPUT_REQUIRED"):
        AntennaTwin().simulate_nominal(plan)
