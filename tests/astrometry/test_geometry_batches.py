"""Пакетная геометрия обязана сохранять скалярные углы и каждый отсчёт trace."""

from copy import deepcopy

import erfa
import numpy as np
import pytest
from scipy.spatial.transform import Rotation

from mission_planner.domain import Action, ScheduleCandidate
from mission_planner.physics.astrometry.geometry import earth_matrix
from mission_planner.physics.astrometry.geometry import earth_matrices
from mission_planner.physics.astrometry.geometry import times
from mission_planner.physics.astrometry.geometry import times_array
from mission_planner.physics.spacecraft.orientation import orientation_margins
from mission_planner.physics.spacecraft.orientation import orientation_margins_batch
from mission_planner.physics.spacecraft.orientation import virk_geometry
from mission_planner.physics.spacecraft.orientation import virk_geometry_batch
from mission_planner.plugins.twin.spacecraft.spacecraft_geometry import geometry_trace
from mission_planner.scenarios.spacecraft.spacecraft import demo_intent


@pytest.mark.parametrize("epoch", ["2014-08-23T08:29:43Z", "2016-12-31T23:59:59Z", "2031-03-12T11:00:00Z"])
def test_vector_astrometry_keeps_scalar_times_angles_and_shield_constraints(epoch):
    rng = np.random.default_rng(708)
    offsets = np.r_[0., .25, 1., 1.25, 2., 3., rng.uniform(5., 259200., 20)]
    positions = rng.normal(size=(len(offsets), 3)) * 1e9
    quaternions = Rotation.random(len(offsets), random_state=rng).as_quat(scalar_first=True)
    config = deepcopy(demo_intent(exposure_s=3., scan_count=1).scenario.config["orientation"])
    config["shield_face_constraints"] = [{"name": "test-face", "normal_body": [0., 1., 0.],
        "body": "Sun", "minimum_incidence_angle_deg": 30.}]
    eop = (1.2e-6, -2e-7, -.32)
    result = orientation_margins_batch(quaternions, positions, epoch, offsets, config, dut1_s=eop[2])
    instant = times_array(epoch, offsets, eop[2])
    matrices = earth_matrices(epoch, offsets, *eop)
    for i, offset in enumerate(offsets):
        assert abs((instant[i] - times(epoch, float(offset), eop[2])).to_value("sec")) < 1e-10
        assert np.allclose(matrices[i], earth_matrix(epoch, float(offset), *eop), atol=2e-14, rtol=0)
        reference = orientation_margins(quaternions[i], positions[i], epoch, float(offset), config, dut1_s=eop[2])
        assert result.keys() == reference.keys()
        for key in reference:
            assert result[key][i] == pytest.approx(reference[key], abs=2e-10)


def test_vector_virk_keeps_geodetic_horizon_and_both_mount_branches():
    epoch = "2020-01-01T00:00:00Z"
    offsets = np.linspace(0., 86400., 37)
    station = erfa.gd2gc(1, .8, .7, 50.)
    positions = np.repeat([[1e9, -1e9, 3e8]], len(offsets), axis=0)
    quaternions = Rotation.random(len(offsets), random_state=9).as_quat(scalar_first=True)
    config = {"mount_to_body_matrix": Rotation.from_euler('xyz', [.2, -.5, .8]).as_matrix().tolist(),
        "az_limits_deg": [-45., 45.], "el_limits_deg": [-45., 125.], "ground_min_elevation_deg": 10.,
        "beam_deg": .3, "attitude_knowledge_deg": .1, "rate_knowledge_deg_s": .01}
    eop = (1.2e-6, -2e-7, -.32)
    result = virk_geometry_batch(quaternions, positions, station, epoch, offsets, eop, config)
    assert {v["radio_visible"] for v in result} == {True, False}
    assert {v["mechanically_visible"] for v in result} == {True, False}
    for i, offset in enumerate(offsets):
        reference = virk_geometry(quaternions[i], positions[i], station, epoch, float(offset), eop, config)
        assert result[i]["radio_visible"] == reference["radio_visible"]
        assert result[i]["mechanically_visible"] == reference["mechanically_visible"]
        assert result[i]["dynamic_status"] == "unknown_dynamic_margin"
        assert result[i]["ground_elevation_deg"] == pytest.approx(reference["ground_elevation_deg"], abs=2e-10)
        assert np.allclose(result[i]["mount_solutions_deg"], reference["mount_solutions_deg"], atol=2e-10, rtol=0)


def test_l3_preserves_every_sample_and_downlink_on_chunk_boundary(monkeypatch):
    monkeypatch.setattr('mission_planner.plugins.twin.spacecraft.spacecraft_geometry.GEOMETRY_BATCH_SIZE', 4)
    source = demo_intent(exposure_s=3., scan_count=1)
    source.scenario.horizon_s = 8.
    payload = source.scenario.config["soap_payload"]
    original = payload["spacecraft"]["quaternion"]
    # Только поворот на одном отсчёте; прореживание или пропуск границы скроет отказ.
    reversed_q = (Rotation.from_quat(original, scalar_first=True) * Rotation.from_rotvec([0., np.pi, 0.])).as_quat(scalar_first=True)
    rows = []
    for offset in range(9):
        quaternion = reversed_q if offset == 4 else original
        rows.append({"time_s": float(offset), **dict(zip(('quat_' + a for a in 'wxyz'), quaternion)),
            **dict(zip(('coord_' + a for a in 'xyz'), payload["spacecraft"]["state_vector"][:3]))})
    downlink = Action(name="missing-link", goal_id="missing-link", target_id="station", kind="downlink_a",
                      start_s=3., duration_s=2.)
    plan = ScheduleCandidate(name="geometry-only", scenario=source.scenario, goals=source.goals, actions=[downlink])
    errors = geometry_trace(plan, rows)
    assert len(rows) == 9 and all("anti_sun_margin_deg" in r for r in rows)
    geometry = [e.time_range[0] for e in errors if e.code == "ORIENTATION_LIMIT"]
    assert geometry == [4.]
    assert [e.time_range[0] for e in errors if e.code == "DOWNLINK_GEOMETRY_MISSING"] == [3., 4., 5.]
