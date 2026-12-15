"""Antennaarray: отдельные цели участия/покрытия и новая версия задачи MSB.

Пример только настраивает synthetic intent. Не запускает GDS, L3/L4, обучение
или загрузку каталога. Серверный evaluate выполняется пользователем отдельно.
"""

import json

from planner import MissionPlanner
from planner.domain import MissionProject
from planner.presets.antenna import network_scan_program


def build_antenna_input(*, seed=42, scan_count=8):
    """Учебная сеть из трёх синтетических станций с одинаковыми приводами."""
    station = {
        "initial_state": {"az_deg": 180., "el_deg": 45.},
        "az_limits_deg": [-180., 540.], "el_limits_deg": [5., 90.],
        "min_elevation_deg": 10.,
        "max_az_speed_deg_s": 10., "max_el_speed_deg_s": 10.,
        "az_acceleration_deg_s2": 5., "el_acceleration_deg_s2": 5.,
        "settle_s": 2.,
    }
    config = {
        "description": "Учебные станции с заданными координатами и пределами движения приводов",
        "eop": {"xp_rad": 0., "yp_rad": 0., "dut1_s": 0.},
        "minimum_stations_per_science_scan": 3,
        "scan_duration_range_s": [20., 30.],
        "geometry_step_s": 5.,
        "constraints": [],
        "target_observations_per_day": 1400,
        "observation_unit": "network_scan",
        "data_latency": {"status": "not_modeled"},
        "gds": {"iterations": 300, "restarts": 2, "repair_steps": 80, "seed": seed},
    }
    # Максимизируем время сканов и охват целей, минимизируем суммарное время станций.
    return network_scan_program(
        seed=seed, scan_count=scan_count, duration_s=25., config=config,
        epoch_utc="2026-10-09T00:00:00Z", horizon_s=float(scan_count * 120 + 60), time_quantum_s=5.,
        station=station, locations_deg=[(-20, 40), (0, 55), (30, 45)], altitude_m=100.,
        offsets_rad_dec_deg=[(-0.65, 10), (0.6, 15), (-0.25, 70), (0.4, -5)],
    )


def main():
    """Сохранить неизменяемый исходник, явно указав независимые статистические цели."""
    project = MissionProject(name="antenna-quality-tutorial")
    original = build_antenna_input(scan_count=2)
    project.add_item(original)
    planner = MissionPlanner(project)
    configured = original.clone()
    configured.name = "antenna-with-coverage"
    configured.scenario.config["science"] = {"sky_coverage": {"nside": 8, "window_s": 120.}}
    # Сохраняем исходные science/geometry цели, добавляя отдельные компоненты.
    configured.scenario.config["objectives"] += [
        {"name": "participation", "source": "science", "metric": "station_scan_count_std", "direction": "min", "unit": "1"},
        {"name": "sky", "source": "science", "metric": "celestial_direction_entropy", "direction": "max", "unit": "1"},
        {"name": "local_sky", "source": "science", "metric": "min_window_station_occupied_fraction", "direction": "max", "unit": "%"},
    ]
    result = planner.configure(project, entity=configured.to_dict())
    assert "sky_coverage" not in original.scenario.config.get("science", {})
    return {"intent": result.name, "sky_coverage": result.scenario.config["science"]["sky_coverage"],
            "objectives": result.scenario.config["objectives"], "computed": False}


if __name__ == "__main__":
    print(json.dumps(main(), ensure_ascii=False, indent=2))
