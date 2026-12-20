"""Единицы L3 КА/SVLBI: SOAP, ресурсы и ограничения ориентации.

Антенный twin объявляет свой независимый контракт. Динамические поля
маховиков и экранов здесь строятся из конфигурации, а не из суффикса поля.
"""

from typing import NamedTuple


class _Number(NamedTuple):
    """Единица модели, границы формы и привязка к паспорту параметров."""
    unit: str
    bounds: dict
    passport: tuple[str, str, str] | None = None  # ID параметра, подпись, физическая величина

    def accepts(self, value):
        """Скалярные границы для уже проверенного конечного числа."""
        return (('minimum' not in self.bounds or value >= self.bounds['minimum'])
                and ('exclusiveMinimum' not in self.bounds or value > self.bounds['exclusiveMinimum'])
                and ('maximum' not in self.bounds or value <= self.bounds['maximum']))


_NONNEGATIVE = {'minimum': 0}
_POSITIVE = {'exclusiveMinimum': 0}
_FRACTION = {'minimum': 0, 'maximum': 1}
_EFFICIENCY = {'exclusiveMinimum': 0, 'maximum': 1}

BATTERY = {
    'initial_charge_ah': _Number('A h', _NONNEGATIVE),
    'capacity_ah': _Number('A h', _POSITIVE,
        ('battery.capacity', 'Ёмкость аккумулятора как электрический заряд', 'charge')),
    'reserve_ah': _Number('A h', _NONNEGATIVE),
    'critical_ah': _Number('A h', _NONNEGATIVE),
    'bus_voltage_v': _Number('V', _POSITIVE,
        ('battery.bus_voltage', 'Напряжение шины для пересчёта Ah в энергию', 'voltage')),
    'charge_efficiency': _Number('1', _EFFICIENCY),
    'discharge_efficiency': _Number('1', _EFFICIENCY),
}

SOLAR_ARRAY = {
    'area_m2': _Number('m2', _POSITIVE,
        ('solar.array_area', 'Активная площадь солнечных батарей', 'area')),
    'efficiency_bol': _Number('1', _EFFICIENCY,
        ('solar.efficiency_bol', 'КПД фотоэлементов в начале эксплуатации', 'dimensionless')),
    'degradation_fraction': _Number('1', _FRACTION,
        ('solar.degradation_fraction', 'Утрата начального КПД в объявленной модели', 'dimensionless')),
    'bus_efficiency': _Number('1', _EFFICIENCY),
    'solar_irradiance_w_m2': _Number('W/m2', _POSITIVE),
}

THERMAL = {
    'initial_temperature_k': _Number('K', _NONNEGATIVE),
    'heat_capacity_j_k': _Number('J/K', _POSITIVE,
        ('thermal.heat_capacity', 'Тепловая ёмкость выбранного изотермического узла', 'heat_capacity')),
    'emissivity': _Number('1', _FRACTION,
        ('thermal.emissivity', 'Излучательная способность радиатора выбранного узла', 'dimensionless')),
    'radiator_area_m2': _Number('m2', _POSITIVE,
        ('thermal.radiator_area', 'Площадь радиатора выбранного узла', 'area')),
    'sink_temperature_k': _Number('K', _NONNEGATIVE),
    'external_heat_w': _Number('W', _NONNEGATIVE),
    'electrical_heat_fraction': _Number('1', _FRACTION),
    'min_temperature_k': _Number('K', _NONNEGATIVE),
    'max_temperature_k': _Number('K', _NONNEGATIVE,
        ('thermal.max_temperature', 'Верхняя допустимая температура выбранного узла', 'temperature')),
    'tolerance_k': _Number('K', _POSITIVE),
    'max_step_s': _Number('s', _POSITIVE),
}

RESOURCE_INPUTS = {'solar_array': SOLAR_ARRAY, 'battery': BATTERY, 'thermal': THERMAL}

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
    **{f'{prefix}.{field}': unit for prefix in (
        'system_instruments.*.observation_contract.instrument', 'receiver_modes.*',
        'svlbi_calibration.contracts.*.receiver_modes.*')
       for field, unit in (('additional_power_w', 'W'), ('recording_streams.*.sample_rate_hz', 'Hz'),
                           ('recording_streams.*.bits_per_sample', '1'), ('recording_streams.*.streams', '1'),
                           ('recording_streams.*.group_fractions.*', '1'))},
    'receiver_modes.*.service_power_w': 'W',
    'receiver_modes.*.service_duration_s': 's',
    'svlbi_calibration.contracts.*.receiver_modes.*.duration_s': 's',
    'svlbi_calibration.contracts.*.receiver_modes.*.windows_s.*.*': 's',
    'svlbi_calibration.contracts.*.receiver_modes.*.roll_rad': 'rad',
    'svlbi_calibration.contracts.*.receiver_modes.*.pointing_tolerance_rad': 'rad',
    'receiver_bands.*.rf_range_ghz.*': 'GHz', 'receiver_bands.*.max_bandwidth_hz': 'Hz',
    'recovery_data_requirements.at_s': 's',
    'hardware_failures.*.at_s': 's',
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
    **{f"resources.{group}.{name}": field.unit
       for group, fields in RESOURCE_INPUTS.items()
       for name, field in fields.items()},
    "resources.storage.capacity_bytes.*": "byte", "resources.storage.initial_used_bytes.*": "byte",
    "resources.formatter.authoritative_mode_power_w.*": "W", "resources.formatter.component_unit_power_w.*": "W",
    "resources.formatter.idle_power_w": "W",
    **{f"{profile}.*.{key}": unit
       for profile in ("resources.solar_generation_w", "resources.base_power_w", "hardware_failures.*.load_w")
       for key, unit in (("start_s", "s"), ("end_s", "s"), ("value", "W"))},
    "resources.thermal.event_time_tolerance_s": "s",
    "orientation.safety_buffer_deg": "deg", "orientation.max_anti_body_angle_deg.*": "deg",
    "orientation.shield_face_constraints.*.minimum_incidence_angle_deg": "deg",
}


# Потери буфера входят в происхождение меток, но отдельные каналы для них не объявлены.
STORAGE_LOSSES = ('storage_lost_buffered_bytes', 'storage_lost_unwritten_bytes', 'storage_lost_initial_bytes')
RESOURCE_FIELDS = {
    'battery_charge_ah': ('electrical', 'A h'), 'battery_reserve_margin_ah': ('electrical', 'A h'),
    'curtailed_energy_j': ('electrical', 'J'), 'load_current_a': ('electrical', 'A'),
    'load_w': ('power_load', 'W'), 'formatter_power_w': ('formatter', 'W'), 'solar_w': ('solar', 'W'),
    'temperature_k': ('thermal', 'K'),
    **{name: ('storage', 'byte') for name in ('storage_used_bytes', 'memory_free_bytes', 'sent_bytes',
        'generated_bytes', 'recorded_bytes', 'downlink_a_bytes', 'downlink_b_bytes', *STORAGE_LOSSES)},
}

NATIVE_FIELDS = {
    **{f'{prefix}_{axis}': unit for prefix, unit in (
        ('coord', 'km'), ('vel', 'km/s'), ('omega', 'rad/s'), ('torque', 'N m'),
        ('rw', 'N m s'), ('ang', 'N m s'), ('center_of_pressure', 'm'))
       for axis in 'xyz'},
    **{f'quat_{axis}': '1' for axis in 'wxyz'},
    **{f'delta_v_{axis}_m_s': 'm/s' for axis in 'xyz'},
    'delta_v_total_m_s': 'm/s', 'mass_kg': 'kg', 'propellant_used_kg': 'kg',
}


def _orientation_margins(orientation, *, available=False):
    """Фиксированные имена SOAP и доступные для условий угловые запасы."""
    fields = {f"anti_{body.lower()}_margin_deg": f"Угловой запас до предела ориентации ({label})"
              for body, label in (("Sun", "Солнце"), ("Earth", "Земля"), ("Moon", "Луна"))
              if not available or body in orientation.get("max_anti_body_angle_deg", {})}
    for face in orientation.get("shield_face_constraints", []):
        fields[f"shield_{face['name']}_margin_deg"] = f"Угловой запас грани экрана «{face['name']}»"
    return fields


def telemetry_units(wheel_count, orientation):
    """Объявить единицы выходов certified SOAP и ресурсного ядра КА."""
    return {
        "time_s": "s", "end_s": "s",
        **{"/transmitter_axes/*/"+field: "deg" for field in ("az_deg","el_deg","pointing_error_deg","beam_margin_deg")},
        **{"/transmitter_axes/*/"+field: "deg/s" for field in ("az_mean_rate_deg_s","el_mean_rate_deg_s")},
        **NATIVE_FIELDS,
        **{key: unit for key, (_, unit) in RESOURCE_FIELDS.items() if key not in STORAGE_LOSSES},
        "storage_free_bytes": "byte", "propellant_kg": "kg",
        "angular_rate_margin_rad_s": "rad/s", "pointing_error_rad": "rad",
        **{f"rw_{i}": "N m s" for i in range(1, wheel_count + 1)},
        **{f"wheel_{i}_margin_nms": "N m s" for i in range(1, wheel_count + 1)},
        **dict.fromkeys(_orientation_margins(orientation), "deg"),
    }
