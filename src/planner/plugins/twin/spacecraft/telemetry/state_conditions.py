"""Скалярные выходы SoapAdapter и ресурсной модели для условий общего опыта."""


def spacecraft_state_sources(scenario):
    """Не включать отсутствующую тепловую модель или необъявленные маховики."""
    from planner.plugins.twin.spacecraft.telemetry.units import telemetry_units

    wheels = len(scenario.config.get("wheel_momentum_limits_nms", []))
    units = telemetry_units(wheels, scenario.config.get("orientation", {}))
    telemetry = {f"omega_{axis}": f"Угловая скорость, {axis}" for axis in "xyz"}
    telemetry.update({f"rw_{i}": f"Момент маховика {i}" for i in range(1, wheels + 1)})
    ephemeris = {
        **{f"coord_{axis}": f"Координата, {axis}" for axis in "xyz"},
        **{f"vel_{axis}": f"Скорость, {axis}" for axis in "xyz"},
        **{f"quat_{axis}": f"Компонента кватерниона, {axis}" for axis in "wxyz"},
    }
    # geometry_trace appends these margins to the actual ephemeris samples read by L3.
    orientation = scenario.config.get("orientation", {})
    for body, label in (("Sun", "Солнце"), ("Earth", "Земля"), ("Moon", "Луна")):
        if body in orientation.get("max_anti_body_angle_deg", {}):
            ephemeris[f"anti_{body.lower()}_margin_deg"] = f"Угловой запас до предела ориентации ({label})"
    for face in orientation.get("shield_face_constraints", []):
        ephemeris[f"shield_{face['name']}_margin_deg"] = f"Угловой запас грани экрана «{face['name']}»"
    resources = {
        "battery_charge_ah": "Заряд батареи",
        "battery_reserve_margin_ah": "Запас заряда над резервом",
        "memory_free_bytes": "Свободная память",
        "propellant_kg": "Масса рабочего тела",
    }
    if scenario.config.get("resources", {}).get("thermal"):
        resources["temperature_k"] = "Температура теплового узла"
    return {
        name: {
            "title": title,
            "selector": {},
            "sampling": sampling,
            "fields": {key: {"title": label, "unit": units[key]} for key, label in fields.items()},
        }
        for name, title, sampling, fields in (
            ("soap_telemetry", "Динамика аппарата", "Выходные отсчёты SOAP; без интерполяции.", telemetry),
            ("soap_ephemeris", "Орбита и ориентация", "Выходные отсчёты SOAP; без интерполяции.", ephemeris),
            (
                "spacecraft_resources",
                "Ресурсы аппарата",
                "Отсчёты ресурсной модели; без интерполяции.",
                resources,
            ),
        )
    }
