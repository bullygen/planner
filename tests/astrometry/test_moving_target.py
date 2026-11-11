"""Геометрическая линия на конечную дальность, без модели радиозадержки."""

import numpy as np
import pytest

from mission_planner.errors import PlannerError
from mission_planner.physics.astrometry import moving_target
from mission_planner.physics.spacecraft.trajectory import SampledTrajectory


def test_topocentric_direction_subtracts_station_and_preserves_coverage(monkeypatch):
    monkeypatch.setattr(moving_target, "earth_matrix", lambda *args: np.eye(3))
    # На экваторе/нулевой долготе X вверх, Y восток, Z север.
    orbit = SampledTrajectory(
        epoch_utc="2026-01-01T00:00:00Z",
        offsets_s=[0.0, 10.0],
        positions_m=[[6378137.0 + 1000.0, 1000.0, 0.0], [6378137.0 + 1000.0, 2000.0, 0.0]],
        velocities_m_s=[[0.0, 100.0, 0.0], [0.0, 100.0, 0.0]],
        frame="geometric_ICRF",
        max_gap_s=10.0,
    )
    direction = moving_target.TrajectoryDirection(
        orbit, {"ecef_m": [6378137.0, 0.0, 0.0]}, orbit.epoch_utc, (0.0, 0.0, 0.0)
    )
    az, el = direction(0.0)
    assert az == pytest.approx(90.0) and el == pytest.approx(45.0)
    assert direction(10.0)[1] == pytest.approx(np.degrees(np.arctan(0.5)))
    assert direction.interval_s == (0.0, 10.0)
    with pytest.raises(PlannerError, match="TRAJECTORY_TIME_OUTSIDE"):
        direction(11.0)
