"""Измените время одного скана и проверьте весь план антенной сети.

Выполните python tutorials/antenna/03_planning_window.py.
GDS ищет время скана внутри окна. Сравните размер сетки и действия вне окна.
Координаты станций и параметры приводов заданы для учебного примера.
"""

import json

from planner import MissionPlanner
from planner.domain import MissionProject
from planner.domain.plans import require_checked


import math
import erfa
from planner.domain import (
    EngineProfile,
    ExperimentIntent,
    Goals,
    ObservationGoal,
    ScenarioSnapshot,
)
from planner.physics.astrometry.geometry import times

def build_antenna_input(*, seed=42, scan_count=8):
    """Каталог источников, состав сети и длительности сканов."""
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
        "description": "Учебные станции с заданными координатами и пределами движения приводов",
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
                                  kind="science_scan", duration_s=25., resources=[s["station_id"] for s in stations]))
    return ExperimentIntent(name="antenna-demo", scenario=scenario, goals=goals, seed=seed)


def main():
    project = MissionProject(name="window-tutorial")
    intent = build_antenna_input(scan_count=4)
    project.add_item(intent)
    planner = MissionPlanner(project)
    original = planner.schedule(intent)
    require_checked(original)
    ordered = sorted(original.actions, key=lambda a: a.start_s)
    i = next(i for i, action in enumerate(ordered) if action.goal_id == "scan-1")
    scan = ordered[i]
    left = ordered[i-1].get_end_s() if i else 0.
    right = scan.get_end_s()
    # Запрашиваем более ранний старт. После правой границы антенны уже
    # переходят к следующей цели по проверенному исходному расписанию.
    shifted = max(left, scan.start_s - original.scenario.time_quantum_s)
    altered = planner.edit(original, changes=[{"action_id": scan.name, "patch": {"start_s": shifted}}])
    repaired = planner.repair(altered, window_s=[left, right], goal_ids=[scan.goal_id])
    require_checked(repaired)
    fixed_before = [a.to_dict() for a in original.actions if a.goal_id != "scan-1"]
    fixed_after = [a.to_dict() for a in repaired.actions if a.goal_id != "scan-1"]
    return {"status": repaired.status, "search_window_s": repaired.diagnostics["search_window_s"],
            "original_grid_cells": original.diagnostics["gds_grid_cells"],
            "local_grid_cells": repaired.diagnostics["gds_grid_cells"], "outside_unchanged": fixed_before == fixed_after,
            "actions": [{"name": a.name, "start_s": a.start_s, "duration_s": a.duration_s} for a in repaired.actions]}


if __name__ == "__main__":
    print(json.dumps(main(), ensure_ascii=False, indent=2))
