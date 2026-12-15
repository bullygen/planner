"""Антенная сеть: отказ станции, F2–F4, инженерные запасы и интервалы.

Запуск: python tutorials/antenna/02_uncertainty.py. Вероятность .01 вымышлена только
для демонстрации стратификации; она не характеризует реальные станции.
При шести реализациях на stratum нельзя подтвердить надёжность .999.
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
    project = MissionProject(name="uncertainty-tutorial")
    intent = build_antenna_input(scan_count=2)
    project.add_item(intent)
    planner = MissionPlanner(project)
    evaluation = planner.evaluate(intent)
    result = planner.assess(evaluation.schedule, configuration={
        "seed": 53,
        "fault_strata": [
            {"name": "nominal", "probability": .99, "changes": []},
            {"name": "station_outage", "probability": .01,
             "changes": [{"path": ["stations", 0, "available"], "value": False}]},
        ],
        "margins": [{"name": "elevation", "field": "elevation_margin_deg", "unit": "deg", "lower": 0.}],
    }, fidelity_policy={
        "stages": [{"tier": "F2", "samples_per_stratum": 2},
                   {"tier": "F3", "samples_per_stratum": 4},
                   {"tier": "F4", "samples_per_stratum": 6}],
        "confidence": .95, "minimum_tier": "F4", "success_probability_threshold": .999,
    })
    keys = ("fidelity", "n_runs", "success_probability", "success_interval", "decision", "confidence",
            "failure_mode_counts", "cvar_exposure_loss", "margin_quantiles", "fidelity_history")
    return {key: result.summary[key] for key in keys}


if __name__ == "__main__":
    print(json.dumps(main(), ensure_ascii=False, indent=2))
