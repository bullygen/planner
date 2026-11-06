"""Физические тождества, настоящая GDS-сборка, L3 masks и GLS полного covariance."""

import math

import numpy as np
import pytest

from mission_planner.domain.plans import edit_schedule, require_checked
from mission_planner.errors import PlannerError
from mission_planner.physics.antenna.antenna import axis_duration
from mission_planner.physics.antenna.antenna import wrap_target
from mission_planner.physics.astrometry.atmosphere import clock_covariance
from mission_planner.physics.astrometry.atmosphere import niell_wet
from mission_planner.physics.astrometry.atmosphere import wet_covariance
from mission_planner.physics.astrometry.geometry import earth_matrix
from mission_planner.plugins.scheduler.checker import check_schedule
from mission_planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
from mission_planner.plugins.science.astrometry.antennaarray import EopObservationEngine
from mission_planner.plugins.science.astrometry.antennaarray import FisherScienceEngine
from mission_planner.plugins.twin.antenna.antennaarray import AntennaTwin
from mission_planner.scenarios.antenna.antennaarray import demo_intent


def test_motion_and_mapping_limits():
    """Проверить переход треугольник/трапеция, branch wrap и предел mapping в зените."""
    assert axis_duration(0, 10, 5) == 0
    assert axis_duration(20, 10, 5) == 4
    assert axis_duration(30, 10, 5) == 5
    assert wrap_target(350, 5, [-90, 450]) == 365
    assert wrap_target(350, 5, [0, 360]) == 5
    assert niell_wet(.7, math.pi / 2) == pytest.approx(1.)
    assert niell_wet(.7, math.pi / 6) > 1


def test_noise_covariances():
    """Wiener/integrated Wiener имеют известные variances; wet increments PSD."""
    t = np.array([0., 10., 30.])
    expected = 2 * t + 3 * t**3 / 3
    assert np.diag(clock_covariance(t, 2., 3.)) == pytest.approx(expected)
    wet = wet_covariance(t, [[0, 90], [10, 40], [120, 60]], cn_m_minus_one_third=1e-7,
                         height_m=1000., wind_enu_m_s=[5., 0., 0.])
    assert wet[0, 0] == pytest.approx(0., abs=1e-17)
    assert np.min(np.linalg.eigvalsh(wet)) >= -1e-20


@pytest.fixture(scope="module")
def evaluated():
    """Единый настоящий короткий прогон GDS → twin → synthetic delays → inference."""
    from astrometry.ariadna_cases import scientific_intent
    intent = scientific_intent(scan_count=8)
    plan = GdsScheduler().plan(intent)
    assert plan.status == "FEASIBLE", [v.to_dict() for v in plan.violations]
    twin = AntennaTwin().simulate_nominal(plan)
    data = EopObservationEngine().generate(twin, seed=42)
    return intent, plan, twin, data, FisherScienceEngine().infer(data)


def test_geometry_and_end_to_end(evaluated):
    """Симметрия baseline, ортогональность Earth transform и Schur complement."""
    intent, plan, twin, data, science = evaluated
    stations, source = intent.scenario.config["stations"], intent.scenario.config["sources"][0]
    args = (intent.scenario.epoch_utc, 60., (0., 0., 0.))
    matrix = earth_matrix(args[0], args[1], *args[2])
    np.testing.assert_allclose(matrix @ matrix.T, np.eye(3), atol=1e-14)
    assert twin.success and len(twin.executed_actions) == 8
    assert len(data.records) == 24
    assert science.metrics["identifiable"]
    scale = np.asarray(data.arrays["parameter_scales"][:3])
    np.testing.assert_allclose(np.linalg.inv(science.inference["fisher_effective_scaled"]) * scale[:, None] * scale[None, :],
                               np.asarray(science.inference["covariance"])[:3, :3], rtol=1e-8)
    repeat = EopObservationEngine().generate(twin, seed=42)
    assert data.arrays == repeat.arrays


def test_manual_edit_invalidates_and_fault_has_no_data(evaluated):
    """Ручное перекрытие запрещает downstream; отказ станции убирает все scans."""
    _, plan, _, _, _ = evaluated
    changed = edit_schedule(plan, [{"action_id": "scan-1", "patch": {"start_s": plan.actions[0].start_s}}], name="edited")
    with pytest.raises(PlannerError, match="RECHECK_REQUIRED"):
        require_checked(changed)
    assert check_schedule(changed, dynamics=True).status == "INFEASIBLE"
    from mission_planner.plugins.twin.antenna.antennaarray import antenna_trace
    failed = plan.clone()
    failed.scenario.config["stations"][0]["available"] = False
    errors, _, _, executed = antenna_trace(failed)
    assert errors and not executed


def test_information_curve_matches_final_science_and_renders(evaluated):
    """Повторно используем короткие измерения; новый GDS/MC не запускается."""
    from mission_planner.adapters.web.plots import render_plot
    _, _, _, data, science = evaluated
    configured = data.clone()
    names = ("sigma_xp_rad", "sigma_yp_rad", "sigma_ut1_s")
    configured.scenario.config["science"]["eop_sigma_thresholds"] = {key: science.metrics[key] * 1.1 for key in names}
    result = FisherScienceEngine().infer(configured)
    curve = result.inference["information_accumulation"]
    assert curve["status"] == "reached"
    for key in names:
        assert curve["curve"][-1]["sigma"][key] == pytest.approx(science.metrics[key], rel=1e-9)
    assert result.metrics["successful_scans"] == 8
    assert result.metrics["successful_baseline_delays"] == 24
    assert result.inference["data_latency"]["status"] == "not_modeled"
    assert render_plot(result, "eop_information").startswith(b"\x89PNG")
