"""Учебная наземная сеть с ограничениями приводов и геометрией ICRF."""
import math
from copy import deepcopy

import erfa
from planner.domain import EngineProfile, ExperimentIntent, Goals, ObservationGoal, ScenarioSnapshot
from planner.physics.astrometry.geometry import times


def network_scan_program(*, seed, scan_count, epoch_utc, horizon_s, time_quantum_s, duration_s,
                         locations_deg, altitude_m, station, offsets_rad_dec_deg, config):
    """Задать цикл сканов всех станций поочерёдно по источникам.

    Пары координат станции содержат долготу и широту. Для каждого источника
    задаются смещение от меридиана в радианах и склонение в градусах.
    """
    instant = times(epoch_utc, 0.0, 0.0)
    meridian = float(erfa.era00(instant.ut1.jd1, instant.ut1.jd2))
    stations = []
    for index, (longitude, latitude) in enumerate(locations_deg):
        position = erfa.gd2gc(1, math.radians(longitude), math.radians(latitude), altitude_m)
        stations.append({
            "station_id": f"synthetic-{index}",
            "name": f"Учебная станция {index + 1}",
            "available": True,
            "ecef_m": position.tolist(),
            **deepcopy(station),
            "provenance": {"kind": "synthetic", "flight_validated": False},
        })
    sources = [
        {
            "source_id": f"source-{i}",
            "ra_rad": (meridian + offset) % (2 * math.pi),
            "dec_rad": math.radians(declination),
            "frame": "ICRF",
            "enabled": True,
            "provenance": {"kind": "synthetic"},
        }
        for i, (offset, declination) in enumerate(offsets_rad_dec_deg)
    ]
    config = {
        **config,
        "sources": sources,
        "stations": stations,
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
        epoch_utc=epoch_utc,
        horizon_s=horizon_s,
        time_quantum_s=time_quantum_s,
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
                duration_s=duration_s,
                resources=[s["station_id"] for s in stations],
            )
        )
    return ExperimentIntent(name="antenna-demo", scenario=scenario, goals=goals, seed=seed)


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
