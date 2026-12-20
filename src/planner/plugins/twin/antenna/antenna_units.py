"""Единицы L3 antennaarray: механика станций и их геометрия."""

AXIS_UNITS = {
    'az_deg': 'deg', 'el_deg': 'deg',
    'az_velocity_deg_s': 'deg/s', 'el_velocity_deg_s': 'deg/s',
}
COUNTER_UNITS = {'cumulative_slew_deg': 'deg', 'long_slew_count': '1'}
DRIVE_UNITS = {**AXIS_UNITS, **COUNTER_UNITS}

CONFIGURATION_UNITS = {
    "geometry_step_s": "s",
    "eop.xp_rad": "rad", "eop.yp_rad": "rad", "eop.dut1_s": "s",
    "sources.*.ra_rad": "rad", "sources.*.dec_rad": "rad",
    "stations.*.ecef_m.*": "m", "stations.*.az_limits_deg.*": "deg", "stations.*.el_limits_deg.*": "deg",
    "stations.*.visibility_numerics.angular_speed_bound_rad_s": "rad/s",
    "stations.*.visibility_numerics.memory_budget_bytes": "B",
    "stations.*.receiver.capacity_bps": "bit/s",
    "stations.*.receiver.beam_deg": "deg", "stations.*.receiver.pointing_error_deg": "deg",
    "stations.*.min_elevation_deg": "deg", "stations.*.settle_s": "s",
    "stations.*.long_slew_threshold_deg": "deg",
    **{f"stations.*.max_{axis}_speed_deg_s": "deg/s" for axis in ("az", "el")},
    **{f"stations.*.{axis}_acceleration_deg_s2": "deg/s2" for axis in ("az", "el")},
    **{f"stations.*.initial_state.{name}": unit for name, unit in DRIVE_UNITS.items()},
}
