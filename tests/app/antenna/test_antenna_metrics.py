"""Аналитические короткие проверки полного covariance и фактического темпа сети."""

import numpy as np

from planner.domain import SyntheticDataset
from tests.app.fixtures.antenna import demo_intent


def correlated_data():
    scenario = demo_intent(scan_count=2).scenario
    scenario.profile.observation, scenario.profile.science = "eop", "fisher"
    scenario.config["science"] = {}
    scenario.config["objectives"] = [{"name":"sigma_ut1", "source":"science", "metric":"sigma_ut1_s", "direction":"min", "unit":"s"}]
    scenario.config["science"]["prior_covariance_scaled"] = (np.eye(3)*100).tolist()
    scenario.config["science"]["eop_sigma_thresholds"] = {"sigma_xp_rad": .85, "sigma_yp_rad": .85, "sigma_ut1_s": .85}
    covariance = np.eye(6) * .8 + .2
    design = np.vstack((np.eye(3), np.eye(3)))
    return SyntheticDataset(name="linear-fixture", scenario=scenario, schedule_hash="fixture",
        records=[{"scan_end_s": 10. if i < 3 else 20.} for i in range(6)],
        arrays={"design": design.tolist(), "covariance": covariance.tolist(), "parameter_scales": [1., 1., 1.]})

__test__ = False
