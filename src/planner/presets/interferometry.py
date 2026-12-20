"""Configure an orbital interferometer, calibrator and three synthetic ground receivers."""
from planner.plugins.scheduler.spacecraft.calibrated_scans import observation_sequence
from planner.presets.spacecraft import build_spacecraft_input, resource_inputs


def interferometer_session(*, seed, scan_count, scan_duration_s, service_s, calibrator_offset_deg, band, sample_rate_hz):
    """Короткое расписание с SOAP, тремя станциями и GP3, без генератора данных.

    Источник, stations/SEFD, sky и post-calibration assumptions синтетические.
    Это проверка цепочки, не готовая программа наблюдений Sgr A* или 2–3 суток.
    """
    import math
    from copy import deepcopy
    import erfa
    from planner.domain import EngineProfile, ExperimentIntent
    from planner.physics.astrometry.geometry import apparent_direction
    from planner.physics.astrometry.geometry import earth_matrix

    base = build_spacecraft_input(seed=seed, exposure_s=scan_duration_s, scan_count=1)
    snapshot = base.snapshot
    from planner.plugins.scheduler.spacecraft.goal_references import goal_reference_fields

    snapshot.domain, snapshot.name = ("svlbi", "svlbi-demo")
    snapshot.goal_reference_fields = goal_reference_fields("svlbi")
    snapshot.profile = EngineProfile(name="svlbi", twin="soap")
    source = snapshot.config["sources"][0]
    source["source_id"] = "synthetic-image-source"
    calibrator = deepcopy(source)
    calibrator["source_id"] = "synthetic-calibrator"
    if calibrator_offset_deg == 0:
        calibrator["provenance"]["co_located_test_calibrator"] = True
    else:
        calibrator["ra_rad"] = (source["ra_rad"] + math.radians(calibrator_offset_deg)) % (2 * math.pi)
        calibrator["provenance"]["ra_offset_deg"] = calibrator_offset_deg
    snapshot.config["sources"].append(calibrator)
    parameters = deepcopy(base.goals.get_items()[0].parameters)
    parameters["recording_streams"] = [
        {
            "sample_rate_hz": sample_rate_hz,
            "bits_per_sample": 2,
            "streams": 2,
            "representation": "real",
            "group_fractions": [0.0, 0.5, 0.5, 0.0, 0.0, 0.0, 0.0],
        }
    ]
    from planner.physics.spacecraft.orientation import attitude_for_target
    ra, dec = calibrator["ra_rad"], calibrator["dec_rad"]
    calibration = deepcopy(parameters)
    if calibrator_offset_deg != 0:
        calibration["target_quaternion_wxyz"] = attitude_for_target(
            [math.cos(dec)*math.cos(ra), math.cos(dec)*math.sin(ra), math.sin(dec)], [1.,0.,0.], [0.,0.,1.], 0.)
    horizon = float((scan_count + scan_count // 3) * (scan_duration_s + service_s) + 4)
    goals, constraints = observation_sequence(
        source["source_id"],
        calibrator["source_id"],
        scan_count=scan_count,
        scan_duration_s=scan_duration_s,
        service_s=service_s,
        calibration_duration_s=scan_duration_s,
        bands=[band],
        routine_parameters=parameters,
        calibration_parameters=calibration,
        service_parameters={"additional_power_w": 20.0},
    )
    snapshot.horizon_s = horizon
    snapshot.config["soap_payload"]["simulation"]["interval"] = horizon
    snapshot.config["constraints"] = constraints
    snapshot.config["resources"] = resource_inputs(horizon)
    snapshot.config["geometry_step_s"] = 5.0
    direction = earth_matrix(snapshot.epoch_utc, 0.0, 0.0, 0.0, 0.0) @ apparent_direction(
        source["ra_rad"], source["dec_rad"], snapshot.epoch_utc, 0.0, 0.0
    )
    lon, lat = (math.atan2(direction[1], direction[0]), math.asin(direction[2]))
    snapshot.config["array_id"] = "synthetic-three-stations"
    snapshot.config["stations"] = [
        {
            "station_id": f"synthetic-{i}",
            "ecef_m": erfa.gd2gc(1, lon + dl, lat + dp, 100.0).tolist(),
            "bands": [band],
            "availability": [[0.0, horizon]],
            "available": True,
            "min_elevation_deg": 10.0,
            "sefd_jy": {band: 2000.0 + i * 100.0},
            "provenance": {"synthetic": True},
        }
        for i, (dl, dp) in enumerate(((-0.2, -0.1), (0.1, 0.1), (0.2, -0.1)))
    ]
    snapshot.config.pop("science", None)
    snapshot.config["planning_metrics"] = {"action_kinds": ["science_scan"]}
    return ExperimentIntent(name="svlbi-demo", snapshot=snapshot, goals=goals, seed=seed)
