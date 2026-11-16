"""Скалярные выходы SoapAdapter и ресурсной модели для условий общего опыта."""


def spacecraft_state_sources(scenario):
    """Не включать отсутствующую тепловую модель или необъявленные маховики."""
    from mission_planner.plugins.twin.spacecraft.spacecraft_units import telemetry_units

    wheels = len(scenario.config.get("wheel_momentum_limits_nms", []))
    units = telemetry_units(wheels, scenario.config.get("orientation", {}))
    telemetry = {f"omega_{axis}": f"Угловая скорость, {axis}" for axis in "xyz"}
    telemetry.update({f"rw_{i}": f"Момент маховика {i}" for i in range(1, wheels + 1)})
    ephemeris = {
        **{f"coord_{axis}": f"Координата, {axis}" for axis in "xyz"},
        **{f"vel_{axis}": f"Скорость, {axis}" for axis in "xyz"},
        **{f"quat_{axis}": f"Компонента кватерниона, {axis}" for axis in "wxyz"},
    }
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
