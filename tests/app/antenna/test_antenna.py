"""Физические тождества, настоящая GDS-сборка, L3 masks и GLS полного covariance."""
import pytest
from planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
from planner.plugins.science.astrometry.antennaarray import EopObservationEngine
from planner.plugins.science.astrometry.antennaarray import FisherScienceEngine
from planner.plugins.twin.antenna.antennaarray import AntennaTwin


@pytest.fixture(scope="module")
def evaluated():
    """Единый настоящий короткий прогон GDS → twin → synthetic delays → inference."""
    from tests.app.astrometry.ariadna_cases import scientific_intent
    intent = scientific_intent(scan_count=8)
    plan = GdsScheduler().plan(intent)
    assert plan.status == "FEASIBLE", [v.to_dict() for v in plan.violations]
    twin = AntennaTwin().simulate_nominal(plan)
    data = EopObservationEngine().generate(twin, seed=42)
    return intent, plan, twin, data, FisherScienceEngine().infer(data)


def test_information_curve_matches_final_science_and_renders(evaluated):
    """Повторно используем короткие измерения; новый GDS/MC не запускается."""
    from aps_app.adapters.web.plots import render_plot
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
