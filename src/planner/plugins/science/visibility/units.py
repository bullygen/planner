"""Входы L4 SVLBI: видности и восстановление изображения; не ресурсная модель КА."""

from planner.domain.data.parameter_units import matched_unit

CONFIGURATION_UNITS = {
    'science.delay_model.block_s': 's', 'science.delay_model.sample_s': 's',
    'science.delay_model.orbit_max_gap_s': 's',
    'science.delay_model.stations.*.velocity_m_per_year.*': 'm/yr',
    'science.delay_model.stations.*.coordinate_epoch_mjd': 'd',
    'science.delay_model.stations.*.axis_offset_m': 'm',
    "receiver_bands.*.rf_range_ghz.*": "GHz", "receiver_bands.*.max_bandwidth_hz": "Hz",
    "eop.xp_rad": "rad", "eop.yp_rad": "rad", "eop.dut1_s": "s",
    "stations.*.visibility_numerics.angular_speed_bound_rad_s": "rad/s",
    "stations.*.visibility_numerics.memory_budget_bytes": "B",
    "geometry_step_s": "s", "sources.*.ra_rad": "rad", "sources.*.dec_rad": "rad",
    "stations.*.ecef_m.*": "m", "stations.*.min_elevation_deg": "deg", "stations.*.sefd_jy.*": "Jy",
    "stations.*.availability.*.*": "s", "stations.*.unavailable.*.*": "s",
    "stations.*.observation_unavailable.*.*": "s",
    "science.spacecraft_sefd_jy.*": "Jy", "science.calibration_covariance_jy2.*.*": "Jy2",
    # Пиксель хранит интегральный flux: его сумма даёт Jy, деления на площадь нет.
    "science.sky_model.image_jy_per_pixel.*.*": "Jy", "science.sky_model.pixel_direction_cosine": "1",
    "science.sky_model.reference_frequency_hz": "Hz", "science.sky_model.spectral_index": "1",
    "science.sky_model.spectral_index.*.*": "1",
    "science.bands.*.frequency_hz": "Hz", "science.bands.*.bandwidth_hz": "Hz",
    "science.bands.*.coherence_time_s": "s", "science.bands.*.correlator_efficiency": "1",
    "science.reconstruction.ridge_precision_jy_minus2": "1/Jy2",
    'science.geometry.sample_interval_s': 's', 'science.geometry.beam_grid.pixel_direction_cosine': '1',
}


def configuration_unit(path, snapshot):
    """Единицы модели видности, входного изображения и параметров восстановления."""
    return matched_unit(path, CONFIGURATION_UNITS)
