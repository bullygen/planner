"""Контракт интерполяции; аналитические полиномы не являются моделью орбиты."""

import numpy as np
import pytest

from mission_planner.errors import PlannerError
from mission_planner.physics.spacecraft.trajectory import SampledTrajectory


def trajectory(**changes):
    times = np.array([0.0, 2.0, 5.0])
    values = {
        "epoch_utc": "2016-12-31T23:59:59Z",
        "offsets_s": times,
        "positions_m": np.column_stack((times**3, 2 * times**2, 3 * times)),
        "velocities_m_s": np.column_stack((3 * times**2, 4 * times, np.full(3, 3.0))),
        "frame": "geometric_ICRF",
        "max_gap_s": 3.0,
    }
    return SampledTrajectory(**(values | changes))


def test_cubic_trajectory_recovers_positions_and_velocities_inside_nodes():
    orbit = trajectory()
    t = np.array([0.0, 0.3, 1.9, 2.0, 3.7, 5.0])
    position, velocity = orbit.sample(t)
    np.testing.assert_allclose(position, np.column_stack((t**3, 2 * t**2, 3 * t)), atol=1e-12)
    np.testing.assert_allclose(velocity, np.column_stack((3 * t**2, 4 * t, np.full(len(t), 3.0))), atol=1e-12)
    data = orbit.to_dict()
    data["positions_m"][0][0] = 999.0
    assert orbit.sample(0.0)[0][0] == 0.0
    assert orbit.offsets("2017-01-01T00:00:00Z", 0.0) == pytest.approx(2.0, abs=1e-9)


@pytest.mark.parametrize(
    "changes",
    [
        {"offsets_s": [0.0, 0.0, 5.0]},
        {"max_gap_s": 1.0},
        {"positions_m": [[0.0, 0.0, 0.0]]},
        {"velocities_m_s": [[0.0, 0.0, 0.0], [0.0, float("nan"), 0.0], [0.0, 0.0, 0.0]]},
        {"offsets_s": ["0", "2", "5"]},
        {"max_gap_s": True},
    ],
)
def test_invalid_or_incomplete_trajectory_does_not_silently_interpolate(changes):
    with pytest.raises(PlannerError, match="TRAJECTORY_INVALID"):
        trajectory(**changes)


@pytest.mark.parametrize("time", [-0.1, 5.1, float("nan"), True])
def test_extrapolation_and_nonphysical_times_are_rejected(time):
    with pytest.raises(PlannerError, match="TRAJECTORY_TIME_"):
        trajectory().sample(time)


def test_unknown_frame_is_not_relabelled():
    with pytest.raises(PlannerError, match="TRAJECTORY_FRAME_UNSUPPORTED"):
        trajectory(frame="EME2000")


def test_saved_trajectory_detects_data_changes():
    from mission_planner.plugins.science.astrometry.trajectories import read_trajectory, trajectory_product
    data=trajectory_product('saved',trajectory())
    restored=read_trajectory(data)
    np.testing.assert_allclose(restored.sample(1.)[0],[1.,2.,3.])
    data.data['positions_m'][0][0]=1.
    with pytest.raises(PlannerError,match='TRAJECTORY_CHANGED'):
        read_trajectory(data)
