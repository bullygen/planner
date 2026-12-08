"""Учебная наземная сеть с ограничениями приводов и геометрией ICRF."""
import math

import erfa
from planner.domain import EngineProfile, ExperimentIntent, Goals, ObservationGoal, ScenarioSnapshot
from planner.physics.astrometry.geometry import times


def build_antenna_input(*, seed=42, scan_count=8):
    """Явные физические входы этого опыта и окна сканов."""
    epoch = "2026-10-09T00:00:00Z"
    instant = times(epoch, 0.0, 0.0)
    meridian = float(erfa.era00(instant.ut1.jd1, instant.ut1.jd2))
    stations = []
    for index, (longitude, latitude) in enumerate(((-20, 40), (0, 55), (30, 45))):
        stations.append(
            {
                "station_id": f"synthetic-{index}",
                "name": f"Учебная станция {index + 1}",
                "available": True,
                "ecef_m": erfa.gd2gc(1, math.radians(longitude), math.radians(latitude), 100.0).tolist(),
                "initial_state": {"az_deg": 180.0, "el_deg": 45.0},
                "az_limits_deg": [-180.0, 540.0],
                "el_limits_deg": [5.0, 90.0],
                "min_elevation_deg": 10.0,
                "max_az_speed_deg_s": 10.0,
                "max_el_speed_deg_s": 10.0,
                "az_acceleration_deg_s2": 5.0,
                "el_acceleration_deg_s2": 5.0,
                "settle_s": 2.0,
                "provenance": {"kind": "synthetic", "flight_validated": False},
            }
        )
    sources = [
        {
            "source_id": f"source-{i}",
            "ra_rad": (meridian + offset) % (2 * math.pi),
            "dec_rad": math.radians(declination),
            "frame": "ICRF",
            "enabled": True,
            "provenance": {"kind": "synthetic"},
        }
        for i, (offset, declination) in enumerate(((-0.65, 10), (0.6, 15), (-0.25, 70), (0.4, -5)))
    ]
    horizon = float(scan_count * 120 + 60)
    config = {
        "description": "Учебные станции с заданными координатами и пределами движения приводов",
        "sources": sources,
        "stations": stations,
        "eop": {"xp_rad": 0.0, "yp_rad": 0.0, "dut1_s": 0.0},
        "minimum_stations_per_science_scan": 3,
        "scan_duration_range_s": [20.0, 30.0],
        "geometry_step_s": 5.0,
        "constraints": [],
        "target_observations_per_day": 1400,
        "observation_unit": "network_scan",
        "data_latency": {"status": "not_modeled"},
        "gds": {"iterations": 300, "restarts": 2, "repair_steps": 80, "seed": seed},
        "planning_metrics": {"action_kinds": ["science_scan"]},
        "objectives": [
            {
                "name": "scheduled_time",
                "source": "planning",
                "metric": "scheduled_time_s",
                "direction": "max",
                "unit": "s",
            },
            {
                "name": "station_time",
                "source": "planning",
                "metric": "resource_time_s",
                "direction": "min",
                "unit": "s",
            },
            {
                "name": "targets",
                "source": "planning",
                "metric": "target_count",
                "direction": "max",
                "unit": "1",
            },
        ],
    }
    scenario = ScenarioSnapshot(
        frame="ICRF",
        name="antenna-demo",
        scenario="antennaarray",
        epoch_utc=epoch,
        horizon_s=horizon,
        time_quantum_s=5.0,
        seed=seed,
        config=config,
        profile=EngineProfile(twin="antenna", name="scheduling"),
        sandbox=True,
    )
    goals = Goals(name="goals")
    for index in range(scan_count):
        goals.add(
            ObservationGoal(
                name=f"scan-{index}",
                target_id=sources[index % len(sources)]["source_id"],
                kind="science_scan",
                duration_s=25.0,
                resources=[s["station_id"] for s in stations],
            )
        )
    return ExperimentIntent(name="antenna-demo", scenario=scenario, goals=goals, seed=seed)
