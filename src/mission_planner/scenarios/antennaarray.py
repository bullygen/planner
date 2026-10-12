"""Воспроизводимый учебный массив; числа не объявляются характеристиками реальных станций."""

import math

import erfa
import numpy as np

from mission_planner.domain import (
    EngineProfile,
    ExperimentIntent,
    Goals,
    ObservationGoal,
    ScenarioSnapshot,
    TimeWindow,
)
from mission_planner.physics.geometry import times


def demo_intent(*, seed=42, scan_count=8):
    """Создать компактный sandbox с явными EOP, prior, механикой и параметрами шума."""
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
            "clock_noise": {"random_walk_s2_per_s": 1e-26, "integrated_walk_s2_per_s3": 1e-33},
            "wet_turbulence": {"cn_m_minus_one_third": 1e-7, "height_m": 1000.,
                               "wind_enu_m_s": [5., 0., 0.], "quadrature_order": 16},
            "provenance": {"kind": "synthetic", "flight_validated": False},
        })
    sources = [{"source_id": f"source-{i}", "ra_rad": (meridian + offset) % (2 * math.pi),
                "dec_rad": math.radians(declination), "frame": "ICRF", "enabled": True,
                "provenance": {"kind": "synthetic"}}
               for i, (offset, declination) in enumerate(((-.65, 10), (.6, 15), (-.25, 70), (.4, -5)))]
    horizon = float(scan_count * 120 + 60)
    # Рад, рад, с, clock offsets [с], drifts [с/с], ZWD [м].
    scales = [1e-8, 1e-8, 1e-4, 1e-10, 1e-10, 1e-13, 1e-13, .01, .01, .01]
    config = {
        "description": "Учебная геометрия и шумы; не каталог физических станций",
        "sources": sources, "stations": stations, "eop": {"xp_rad": 0., "yp_rad": 0., "dut1_s": 0.},
        "minimum_stations_per_science_scan": 3, "scan_duration_range_s": [20., 30.],
        "geometry_step_s": 5., "constraints": [], "target_observations_per_day": 1400,
        "observation_unit": "network_scan", "data_latency": {"status": "not_modeled"},
        "gds": {"iterations": 300, "restarts": 2, "repair_steps": 80, "seed": seed},
        "objectives": [
            {"name": "sigma_ut1", "source": "science", "metric": "sigma_ut1_s", "direction": "min", "unit": "s"},
            {"name": "elevation_margin", "source": "telemetry", "metric": "elevation_margin_deg",
             "reduction": "min", "direction": "max", "unit": "deg"},
        ],
        "science": {"parameter_scales": scales, "true_parameter_offsets": [0.] * len(scales),
                    "delay_sigma_ps": 20.,
                    "prior_covariance_scaled": np.diag([1e4] * 3 + [100.] * 4 + [1.] * 3).tolist()},
    }
    scenario = ScenarioSnapshot(frame="ICRF", name="antenna-demo", scenario="antennaarray", epoch_utc=epoch,
                                horizon_s=horizon, time_quantum_s=5., seed=seed, config=config,
                                profile=EngineProfile(twin="antenna", observation="eop", science="fisher", name="classic"), sandbox=True)
    goals = Goals(name="goals")
    for index in range(scan_count):
        goals.add(ObservationGoal(name=f"scan-{index}", target_id=sources[index % len(sources)]["source_id"],
                                  kind="science_scan", duration_s=25., resources=[s["station_id"] for s in stations],
                                  windows=[TimeWindow(name="window", start_s=60. + index * 120,
                                                      end_s=100. + index * 120)]))
    return ExperimentIntent(name="antenna-demo", scenario=scenario, goals=goals, seed=seed)
