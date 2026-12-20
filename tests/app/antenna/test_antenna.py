"""Физические тождества, настоящая GDS-сборка, L3 masks и GLS полного covariance."""
import pytest
from planner.plugins.science.astrometry.antennaarray import FisherScienceEngine
from tests.fixtures.antenna import evaluated as evaluated


def test_information_curve_matches_final_science_and_renders(evaluated):
    """Повторно используем короткие измерения; новый GDS/MC не запускается."""
    from planner.runtime.plots import render_plot
    _, _, _, data, science = evaluated
    configured = data.clone()
    names = ("sigma_xp_rad", "sigma_yp_rad", "sigma_ut1_s")
    configured.snapshot.config["science"]["eop_sigma_thresholds"] = {key: science.metrics[key] * 1.1 for key in names}
    result = FisherScienceEngine().infer(configured)
    curve = result.inference["information_accumulation"]
    assert curve["status"] == "reached"
    for key in names:
        assert curve["curve"][-1]["sigma"][key] == pytest.approx(science.metrics[key], rel=1e-9)
    assert result.metrics["successful_scans"] == 8
    assert result.metrics["successful_baseline_delays"] == 24
    assert result.inference["data_latency"]["status"] == "not_modeled"
    assert render_plot(result, "eop_information").startswith(b"\x89PNG")
