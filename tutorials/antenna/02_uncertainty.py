"""Антенная сеть: отказ станции, F2–F4, инженерные запасы и интервалы.

Запуск: python tutorials/antenna/02_uncertainty.py. Вероятность .01 вымышлена только
для демонстрации стратификации; она не характеризует реальные станции.
При шести реализациях на stratum нельзя подтвердить надёжность .999.
"""

import json

from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import MissionProject


import math
import erfa
from mission_planner.domain import (
    EngineProfile,
    ExperimentIntent,
    Goals,
    ObservationGoal,
    ScenarioSnapshot,
    TimeWindow,
)
from mission_planner.physics.astrometry.geometry import times

def build_antenna_input(*, seed=42, scan_count=8):
    """Явные физические входы этого опыта и окна сканов."""
    epoch = "2026-10-09T00:00:00Z"
    instant = times(epoch, 0., 0.)
    meridian = float(erfa.era00(instant.ut1.jd1, instant.ut1.jd2))
    stations = []
    for index, (longitude, latitude) in enumerate(((-20, 40), (0, 55), (30, 45))):
        stations.append({
            "station_id": f"synthetic-{index}", "name": f"Учебная станция {index + 1}",
            "available": True,
            "ecef_m": erfa.gd2gc(1, math.radians(longitude), math.radians(latitude), 100.).tolist(),
            "initial_state": {"az_deg": 180., "el_deg": 45.},
            "az_limits_deg": [-180., 540.], "el_limits_deg": [5., 90.], "min_elevation_deg": 10.,
            "max_az_speed_deg_s": 10., "max_el_speed_deg_s": 10.,
            "az_acceleration_deg_s2": 5., "el_acceleration_deg_s2": 5., "settle_s": 2.,
            "provenance": {"kind": "synthetic", "flight_validated": False},
        })
    sources = [{"source_id": f"source-{i}", "ra_rad": (meridian + offset) % (2 * math.pi),
                "dec_rad": math.radians(declination), "frame": "ICRF", "enabled": True,
                "provenance": {"kind": "synthetic"}}
               for i, (offset, declination) in enumerate(((-.65, 10), (.6, 15), (-.25, 70), (.4, -5)))]
    horizon = float(scan_count * 120 + 60)
    config = {
        "description": "Учебная геометрия и ограничения движения; не каталог физических станций",
        "sources": sources, "stations": stations, "eop": {"xp_rad": 0., "yp_rad": 0., "dut1_s": 0.},
        "minimum_stations_per_science_scan": 3, "scan_duration_range_s": [20., 30.],
        "geometry_step_s": 5., "constraints": [], "target_observations_per_day": 1400,
        "observation_unit": "network_scan", "data_latency": {"status": "not_modeled"},
        "gds": {"iterations": 300, "restarts": 2, "repair_steps": 80, "seed": seed},
        "planning_metrics": {"action_kinds": ["science_scan"]},
        "objectives": [
            {"name": "scheduled_time", "source": "planning", "metric": "scheduled_time_s", "direction": "max", "unit": "s"},
            {"name": "station_time", "source": "planning", "metric": "resource_time_s", "direction": "min", "unit": "s"},
            {"name": "targets", "source": "planning", "metric": "target_count", "direction": "max", "unit": "1"},
        ],
    }
    scenario = ScenarioSnapshot(frame="ICRF", name="antenna-demo", scenario="antennaarray", epoch_utc=epoch,
                                horizon_s=horizon, time_quantum_s=5., seed=seed, config=config,
                                profile=EngineProfile(twin="antenna", name="scheduling"), sandbox=True)
    goals = Goals(name="goals")
    for index in range(scan_count):
        goals.add(ObservationGoal(name=f"scan-{index}", target_id=sources[index % len(sources)]["source_id"],
                                  kind="science_scan", duration_s=25., resources=[s["station_id"] for s in stations],
                                  windows=[TimeWindow(name="window", start_s=60. + index * 120,
                                                      end_s=100. + index * 120)]))
    return ExperimentIntent(name="antenna-demo", scenario=scenario, goals=goals, seed=seed)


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
