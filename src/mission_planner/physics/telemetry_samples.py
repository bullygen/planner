"""L3: приведение исходных состояний антенн и КА к общему формату проверки блоков."""


def antenna_state_samples(scenario, trace):
    """В антенной трассе координаты относятся к концу скана, а не time_s начала."""
    for station in scenario.config["stations"]:
        yield _station_row(0., station["station_id"], station["initial_state"])
    for row in trace:
        if "station_id" in row:
            yield _station_row(row["end_s"], row["station_id"], row)
        elif "time_s" in row:
            yield row


def _station_row(time_s, station_id, values):
    return {"time_s": time_s, **{"stations." + station_id + "." + key: value
            for key, value in values.items() if key not in ("time_s", "start_s", "end_s")}}


def spacecraft_state_samples(scenario, trace):
    """Начальные условия ресурсной модели и фактические отсчёты SOAP/балансов."""
    resources = scenario.config.get("resources", {})
    if resources:
        battery, storage = resources["battery"], resources["storage"]
        yield {"time_s": 0., "battery_charge_ah": battery["initial_charge_ah"],
               "battery_reserve_margin_ah": battery["initial_charge_ah"] - battery["reserve_ah"],
               "storage_used_bytes": storage["initial_used_bytes"],
               "memory_free_bytes": sum(c-u for c, u in zip(storage["capacity_bytes"], storage["initial_used_bytes"])),
               "propellant_kg": resources["initial_propellant_kg"],
               "temperature_k": (resources.get("thermal") or {}).get("initial_temperature_k")}
    yield from (row for row in trace if "time_s" in row)
