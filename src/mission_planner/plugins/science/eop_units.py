"""Входы L4 antennaarray: задержки, часы, тропосфера и физические параметры ПВЗ."""

from mission_planner.domain.parameter_units import matched_unit

CONFIGURATION_UNITS = {
    "sources.*.quality.custom_weight": "1", "science.sky_coverage.window_s": "s",
    "science.delay_sigma_ps": "ps", "science.prior_covariance_scaled.*.*": "1",
    "science.eop_sigma_thresholds.sigma_xp_rad": "rad", "science.eop_sigma_thresholds.sigma_yp_rad": "rad",
    "science.eop_sigma_thresholds.sigma_ut1_s": "s",
    "stations.*.clock_noise.random_walk_s2_per_s": "s", "stations.*.clock_noise.integrated_walk_s2_per_s3": "1/s",
    "stations.*.wet_turbulence.cn_m_minus_one_third": "m**(-1/3)",
    "stations.*.wet_turbulence.height_m": "m", "stations.*.wet_turbulence.wind_enu_m_s.*": "m/s",
}


def configuration_unit(path, scenario):
    """Порядок компонентов совпадает с design matrix EopObservationEngine."""
    if len(path) == 3 and path[:2] in (["science", "parameter_scales"], ["science", "true_parameter_offsets"]):
        count = len(scenario.config.get("stations", []))
        units = ["rad", "rad", "s", *(["s"] * max(count - 1, 0)),
                 *(["1"] * max(count - 1, 0)), *(["m"] * count)]
        index = path[2]
        if type(index) is int and 0 <= index < len(units):
            return units[index]
        return None
    return matched_unit(path, CONFIGURATION_UNITS)
