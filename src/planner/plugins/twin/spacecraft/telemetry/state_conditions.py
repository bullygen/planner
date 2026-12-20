"""Скалярные выходы SoapAdapter и ресурсной модели для условий общего опыта."""


def spacecraft_state_sources(scenario):
    """Не включать отсутствующую тепловую модель или необъявленные маховики."""
    from planner.plugins.twin.spacecraft.telemetry.units import _orientation_margins, telemetry_units

    wheels = len(scenario.config.get("wheel_momentum_limits_nms", []))
    orientation = scenario.config.get("orientation", {})
    units = telemetry_units(wheels, orientation)
    telemetry = {f"omega_{axis}": f"Угловая скорость, {axis}" for axis in "xyz"}
    telemetry.update({f"rw_{i}": f"Момент маховика {i}" for i in range(1, wheels + 1)})
    ephemeris = {
        **{f"coord_{axis}": f"Координата, {axis}" for axis in "xyz"},
        **{f"vel_{axis}": f"Скорость, {axis}" for axis in "xyz"},
        **{f"quat_{axis}": f"Компонента кватерниона, {axis}" for axis in "wxyz"},
    }
    ephemeris.update(_orientation_margins(orientation, available=True))
    resources = {
        "battery_charge_ah": "Заряд батареи",
        "battery_reserve_margin_ah": "Запас заряда над резервом",
        "memory_free_bytes": "Свободная память",
        "propellant_kg": "Масса рабочего тела",
    }
    if scenario.config.get("resources", {}).get("thermal"):
        resources["temperature_k"] = "Температура теплового узла"

    def group(title, fields, source="Выходные отсчёты SOAP"):
        return {
            "title": title,
            "selector": {},
            "sampling": source + "; без интерполяции.",
            "fields": {key: {"title": label, "unit": units[key]} for key, label in fields.items()},
        }

    return {
        "soap_telemetry": group("Динамика аппарата", telemetry),
        "soap_ephemeris": group("Орбита и ориентация", ephemeris),
        "spacecraft_resources": group("Ресурсы аппарата", resources, "Отсчёты ресурсной модели"),
    }
