"""Поля существующей модели привода для условий общего опыта."""


def antenna_state_sources(station_id):
    """Единицы принадлежат тому же reader, который оценивает условие в L3."""
    from mission_planner.plugins.twin.antenna.antenna_routines import STATE_UNITS

    titles = {
        "az_deg": "Азимут",
        "el_deg": "Угол места",
        "az_velocity_deg_s": "Скорость оси азимута",
        "el_velocity_deg_s": "Скорость оси угла места",
        "cumulative_slew_deg": "Накопленный поворот",
        "long_slew_count": "Число длинных перенаведений",
    }
    return {
        "antenna_station": {
            "title": "Состояние привода",
            "selector": {"station_id": station_id},
            "resource_id": station_id,
            "sampling": "Сетка времени модели; состояние на входе действия читается точно.",
            "fields": {key: {"title": title, "unit": STATE_UNITS[key]} for key, title in titles.items()},
        }
    }
