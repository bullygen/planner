"""Единицы L3 КА/SVLBI: SOAP, ресурсы и ограничения ориентации.

Антенный twin объявляет свой независимый контракт. Динамические поля
маховиков и экранов здесь строятся из конфигурации, а не из суффикса поля.
"""

CONFIGURATION_UNITS = {
    'system_transmitters.*.rate_bps': 'bit/s',
    'system_transmitters.*.additional_power_w': 'W',
    'system_transmitters.*.group_fractions.*': '1',
    'system_transmitters.*.mount.mount_to_body_matrix.*.*': '1',
    **{f'system_transmitters.*.mount.{key}': 'deg' for key in
       ('az_limits_deg.*', 'el_limits_deg.*', 'ground_min_elevation_deg', 'beam_deg', 'attitude_knowledge_deg')},
    **{f'system_transmitters.*.mount.{key}': 'deg/s' for key in ('rate_knowledge_deg_s', 'max_direction_rate_deg_s')},
    'system_transmitters.*.mount.axis_drive.initial_deg.*': 'deg',
    'system_transmitters.*.mount.axis_drive.max_speed_deg_s.*': 'deg/s',
    'system_transmitters.*.mount.axis_drive.acceleration_deg_s2.*': 'deg/s2',
    'system_transmitters.*.mount.axis_drive.prepoint_s': 's',
    'system_instruments.*.mount.position_m.*': 'm',
    'system_instruments.*.mount.quaternion_wxyz.*': '1',
    'system_instruments.*.observation_contract.roll_rad': 'rad',
    'system_instruments.*.observation_contract.pointing_tolerance_rad': 'rad',
    'system_instruments.*.observation_contract.instrument.additional_power_w': 'W',
    'system_instruments.*.observation_contract.instrument.recording_streams.*.sample_rate_hz': 'Hz',
    **{f'system_instruments.*.observation_contract.instrument.recording_streams.*.{field}': '1'
       for field in ('bits_per_sample', 'streams', 'group_fractions.*')},
    'receiver_modes.*.additional_power_w': 'W', 'receiver_modes.*.service_power_w': 'W',
    'receiver_modes.*.service_duration_s': 's',
    'receiver_modes.*.recording_streams.*.sample_rate_hz': 'Hz',
    'receiver_modes.*.recording_streams.*.bits_per_sample': '1',
    'receiver_modes.*.recording_streams.*.streams': '1',
    'receiver_modes.*.recording_streams.*.group_fractions.*': '1',
    'svlbi_calibration.contracts.*.receiver_modes.*.additional_power_w': 'W',
    'svlbi_calibration.contracts.*.receiver_modes.*.duration_s': 's',
    'svlbi_calibration.contracts.*.receiver_modes.*.windows_s.*.*': 's',
    'svlbi_calibration.contracts.*.receiver_modes.*.roll_rad': 'rad',
    'svlbi_calibration.contracts.*.receiver_modes.*.pointing_tolerance_rad': 'rad',
    'svlbi_calibration.contracts.*.receiver_modes.*.recording_streams.*.sample_rate_hz': 'Hz',
    'svlbi_calibration.contracts.*.receiver_modes.*.recording_streams.*.bits_per_sample': '1',
    'svlbi_calibration.contracts.*.receiver_modes.*.recording_streams.*.streams': '1',
    'svlbi_calibration.contracts.*.receiver_modes.*.recording_streams.*.group_fractions.*': '1',
    'receiver_bands.*.rf_range_ghz.*': 'GHz', 'receiver_bands.*.max_bandwidth_hz': 'Hz',
    'recovery_data_requirements.at_s': 's',
    'hardware_failures.*.at_s': 's',
    **{f'hardware_failures.*.load_w.*.{key}': unit for key, unit in
       (('start_s', 's'), ('end_s', 's'), ('value', 'W'))},
    'observation_failures.*.start_s': 's', 'observation_failures.*.end_s': 's',
    'ground_station_unavailability.*.start_s': 's', 'ground_station_unavailability.*.end_s': 's',
    # Certified SOAP: орбита в km/km/s, масса/инерция корпуса и механизмов в SI.
    "soap_payload.simulation.interval": "s", "soap_payload.simulation.step": "s",
    **{f"soap_payload.geometry.{group}.parameters.*.{field}": unit for group in ("polygons","solar_panels")
       for field,unit in (("position.*","m"),("normal.*","1"),("area","m2"),("reflectivity","1"),("specularity","1"))},
    "soap_payload.simulation.output_step": "s", "soap_payload.spacecraft.mass": "kg",
    "soap_payload.spacecraft.inertia_tensor.*": "kg m2", "soap_payload.spacecraft.angular_velocity.*": "rad/s",
    **{f"soap_payload.spacecraft.state_vector.{i}": "km" if i < 3 else "km/s" for i in range(6)},
    **{f"soap_payload.control_systems.reaction_wheels.parameters.*.{field}": unit for field, unit in (
        ("location.*", "m"), ("angles.*", "deg"), ("inertia.*", "kg m2"),
        ("mass", "kg"), ("initial_speed.*", "rad/s"), ("speed_limit", "rad/s"))},
    **{f"soap_payload.control_systems.pulse_engines.parameters.*.{field}": unit for field, unit in (
        ("position.*", "m"), ("effective_exhaust_velocity_body_m_s.*", "m/s"),
        ("propellant_mass_kg", "kg"), ("max_thrust_n", "N"))},
    "wheel_momentum_limits_nms.*": "N m s",
    "resources.initial_propellant_kg": "kg", "resources.propellant_reserve_kg": "kg",
    "resources.integration_step_s": "s",
    "resources.solar_array.area_m2": "m2", "resources.solar_array.solar_irradiance_w_m2": "W/m2",
    **{f"resources.solar_array.{field}": "1" for field in ('efficiency_bol', 'degradation_fraction', 'bus_efficiency')},
    **{f"resources.battery.{field}_ah": "A h" for field in ("initial_charge", "capacity", "reserve", "critical")},
    "resources.battery.bus_voltage_v": "V",
    "resources.battery.charge_efficiency": "1", "resources.battery.discharge_efficiency": "1",
    "resources.storage.capacity_bytes.*": "byte", "resources.storage.initial_used_bytes.*": "byte",
    "resources.formatter.authoritative_mode_power_w.*": "W", "resources.formatter.component_unit_power_w.*": "W",
    "resources.formatter.idle_power_w": "W",
    **{f"resources.{profile}.*.{key}": unit for profile in ("solar_generation_w", "base_power_w")
       for key, unit in (("start_s", "s"), ("end_s", "s"), ("value", "W"))},
    **{f"resources.thermal.{field}": "K" for field in ("initial_temperature_k", "min_temperature_k",
       "max_temperature_k", "sink_temperature_k", "tolerance_k")},
    "resources.thermal.heat_capacity_j_k": "J/K", "resources.thermal.radiator_area_m2": "m2",
    "resources.thermal.external_heat_w": "W", "resources.thermal.max_step_s": "s",
    "resources.thermal.event_time_tolerance_s": "s",
    "resources.thermal.emissivity": "1", "resources.thermal.electrical_heat_fraction": "1",
    "orientation.safety_buffer_deg": "deg", "orientation.max_anti_body_angle_deg.*": "deg",
    "orientation.shield_face_constraints.*.minimum_incidence_angle_deg": "deg",
}


def telemetry_units(wheel_count, orientation):
    """Объявить единицы выходов certified SOAP и ресурсного ядра КА."""
    return {
        "time_s": "s", "end_s": "s",
        **{"/transmitter_axes/*/"+field: "deg" for field in ("az_deg","el_deg","pointing_error_deg","beam_margin_deg")},
        **{"/transmitter_axes/*/"+field: "deg/s" for field in ("az_mean_rate_deg_s","el_mean_rate_deg_s")},
        "battery_charge_ah": "A h", "battery_reserve_margin_ah": "A h",
        "storage_used_bytes": "byte", "storage_free_bytes": "byte", "memory_free_bytes": "byte", "sent_bytes": "byte",
        "generated_bytes": "byte", "recorded_bytes": "byte",
        "downlink_a_bytes": "byte", "downlink_b_bytes": "byte",
        "formatter_power_w": "W", "load_w": "W", "solar_w": "W", "load_current_a": "A",
        "temperature_k": "K", "propellant_kg": "kg", "mass_kg": "kg", "propellant_used_kg": "kg",
        "delta_v_total_m_s": "m/s", "curtailed_energy_j": "J",
        "angular_rate_margin_rad_s": "rad/s", "pointing_error_rad": "rad",
        **{f"delta_v_{axis}_m_s": "m/s" for axis in "xyz"},
        **{f"rw_{i}": "N m s" for i in range(1, wheel_count + 1)},
        **{f"wheel_{i}_margin_nms": "N m s" for i in range(1, wheel_count + 1)},
        **{f"omega_{axis}": "rad/s" for axis in "xyz"},
        **{f"coord_{axis}": "km" for axis in "xyz"},
        **{f"vel_{axis}": "km/s" for axis in "xyz"},
        **{f"torque_{axis}": "N m" for axis in "xyz"},
        **{f"rw_{axis}": "N m s" for axis in "xyz"},
        **{f"ang_{axis}": "N m s" for axis in "xyz"},
        **{f"center_of_pressure_{axis}": "m" for axis in "xyz"},
        **{f"quat_{axis}": "1" for axis in "wxyz"},
        **{f"anti_{body}_margin_deg": "deg" for body in ("earth", "sun", "moon")},
        **{f"shield_{item['name']}_margin_deg": "deg" for item in orientation.get("shield_face_constraints", [])},
    }
