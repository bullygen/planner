"""Синтетическая геометрия для проверки единого состояния привода, не радиоканала."""

from planner.domain import (
    Action,
    EngineProfile,
    Goals,
    ObservationGoal,
    ScenarioSnapshot,
    ScheduleCandidate,
    TimeWindow,
)
from planner.physics.spacecraft.trajectory import SampledTrajectory
from planner.plugins.scheduler.checker import check_schedule


def receiver_plan():
    station = {
        "ecef_m": [6378137.0, 0.0, 0.0],
        "initial_state": {"az_deg": 4.0, "el_deg": 1.0},
        "az_limits_deg": [-180.0, 540.0],
        "el_limits_deg": [-5.0, 89.0],
        "min_elevation_deg": -5.0,
        "max_az_speed_deg_s": 50.0,
        "max_el_speed_deg_s": 50.0,
        "az_acceleration_deg_s2": 100.0,
        "el_acceleration_deg_s2": 100.0,
        "settle_s": 0.1,
        "receiver": {
            "beam_deg": 1.0,
            "pointing_error_deg": 0.02,
            "pointing_source": "Учебный предел ошибки сопровождения на всём интервале",
        },
        "visibility_numerics": {"angular_speed_bound_rad_s": 0.1},
    }
    from copy import deepcopy

    stations = [{**deepcopy(station), "station_id": name} for name in ("a", "b", "c")]
    scene = ScenarioSnapshot(
        name="receiver",
        scenario="antennaarray",
        epoch_utc="2026-01-01T00:00:00Z",
        horizon_s=30.0,
        time_quantum_s=1.0,
        sandbox=True,
        profile=EngineProfile(name="antenna", twin="antenna"),
        config={
            "stations": stations,
            "sources": [{"source_id": "star", "frame": "ICRF", "ra_rad": 0.0, "dec_rad": 0.0}],
            "eop": {"xp_rad": 0.0, "yp_rad": 0.0, "dut1_s": 0.0},
            "minimum_stations_per_science_scan": 3,
            "scan_duration_range_s": [1.0, 3.0],
            "geometry_step_s": 0.5,
        },
    )
    goals = Goals(name="program")
    actions = []
    for name, kind, target, start, duration, resources in (
        ("before", "science_scan", "star", 5.0, 1.0, ["a", "b", "c"]),
        ("contact", "receive", "spacecraft", 15.0, 2.0, ["a"]),
        ("after", "science_scan", "star", 25.0, 1.0, ["a", "b", "c"]),
    ):
        goals.add(
            ObservationGoal(
                name=name,
                kind=kind,
                target_id=target,
                duration_s=duration,
                resources=resources,
                windows=[TimeWindow(name="fixed", start_s=start, end_s=start + duration)],
            )
        )
        actions.append(
            Action(
                name=name,
                goal_id=name,
                kind=kind,
                target_id=target,
                start_s=start,
                duration_s=duration,
                resources=resources,
            )
        )
    trajectory = SampledTrajectory(
        epoch_utc=scene.epoch_utc,
        offsets_s=[0.0, 30.0],
        positions_m=[[6379137.0, 5000.0, 1200.0], [6379137.0, 5300.0, 1200.0]],
        velocities_m_s=[[0.0, 10.0, 0.0], [0.0, 10.0, 0.0]],
        frame="geometric_ICRF",
        max_gap_s=30.0,
        provenance={"kind": "analytic_test"},
    )
    return check_schedule(
        ScheduleCandidate(name="program", scenario=scene, goals=goals, actions=actions)
    ), trajectory

__test__ = False
