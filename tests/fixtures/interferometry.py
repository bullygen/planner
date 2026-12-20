"""Historical synthetic inputs used only for numerical regression."""

import math

from copy import deepcopy

from planner.domain import TimeWindow
from planner.plugins.scheduler.spacecraft.calibrated_scans import observation_sequence
from tests.fixtures.spacecraft import demo_resources


def catalogue_demo_intent(*, seed=42):
    """КРСДБ: синтетические измерения, два отдельных калибратора и отвергнутый третий.

    Короткая интеграционная задача; не каталог ALMA и не параметры реальных AGN.
    Окна науки фиксированы, обслуживание/калибровку размещает GDS с native slew.
    """
    from planner.plugins.science.data_products import CALIBRATION, table_product

    intent = demo_intent(seed=seed, scan_count=3)
    snapshot, horizon = intent.snapshot, 180.
    snapshot.horizon_s = horizon
    for station in snapshot.config['stations']:
        station['availability'] = [[0., horizon]]
    snapshot.config["soap_payload"]["simulation"]["interval"] = horizon
    snapshot.config["resources"] = demo_resources(horizon)
    snapshot.config["orientation"]["reference_axis_body"] = [0., 0., 1.]
    source = snapshot.config["sources"][0]
    snapshot.config["sources"] = [source]
    sources, contracts = [], {}
    for sid, offset, variability in (("synthetic-near", .001, .01), ("synthetic-far", .003, .02),
                                     ("synthetic-variable", .0001, .5)):
        calibrator = dict(deepcopy(source), source_id=sid, ra_rad=(source["ra_rad"] + offset) % (2 * math.pi),
            roles=["phase"], priority=1., measurements={"GP3": {"epoch_utc": snapshot.epoch_utc,
                "evidence_ref": "synthetic integration fixture; no measured sky source",
                "flux_jy": 2., "compact_fraction": .95, "fractional_variability": variability}})
        sources.append(calibrator)
    calibration = next(g for g in intent.goals.get_items() if g.kind == "calibration_scan")
    calibration.windows = [TimeWindow(name="free-calibration", start_s=38., end_s=horizon - 2.)]
    service = intent.goals.get(calibration.parameters["service_goal_id"])
    service.windows = [TimeWindow(name="free-service", start_s=36., end_s=horizon - 12.)]
    request = {"role": "phase", "bands": ["GP3"], "max_separation_deg": 1., "minimum_flux_jy": {"GP3": 1.},
        "minimum_compactness": .8, "max_fractional_variability": .1, "max_measurement_age_days": 30.,
        "required_station_ids": [s["station_id"] for s in snapshot.config["stations"]]}
    calibration.parameters["calibration_request"] = request
    for candidate in sources:
        contracts[candidate["source_id"]] = {"duration_s": 10., "windows_s": [[38., horizon - 2.]],
            "roll_rad": 0., "pointing_tolerance_rad": 1e-4, "additional_power_w": 20., "bands": ["GP3"],
            "recording_streams": deepcopy(calibration.parameters["recording_streams"]), "provenance": {"synthetic": True}}
    snapshot.config["svlbi_calibration"] = {"catalogue": table_product(CALIBRATION, name="synthetic-svlbi-calibrators", sources=sources).to_dict(),
        "contracts": contracts, "selection_order": ["slew_s"], "max_combinations": 4}
    intent.name = "svlbi-catalogue-demo"
    return intent

def demo_intent(*, seed=42, scan_count=6, service_s=2.):
    """Короткое расписание с SOAP, тремя станциями и GP3, без генератора данных.

Источник, stations/SEFD, sky и post-calibration assumptions синтетические.
Это проверка цепочки, не готовая программа наблюдений Sgr A* или 2–3 суток.
"""
    import math

    import erfa

    from planner.domain import EngineProfile, ExperimentIntent
    from planner.physics.astrometry.geometry import apparent_direction
    from planner.physics.astrometry.geometry import earth_matrix
    from tests.fixtures.spacecraft import demo_intent as spacecraft_demo

    base = spacecraft_demo(seed=seed, exposure_s=10., scan_count=1)
    snapshot = base.snapshot
    from planner.plugins.scheduler.spacecraft.goal_references import goal_reference_fields
    snapshot.domain, snapshot.name = "svlbi", "svlbi-demo"
    snapshot.goal_reference_fields = goal_reference_fields("svlbi")
    snapshot.profile = EngineProfile(name="svlbi", twin="soap")
    source = snapshot.config["sources"][0]
    source["source_id"] = "synthetic-image-source"
    calibrator = deepcopy(source)
    calibrator["source_id"] = "synthetic-calibrator"
    calibrator["provenance"]["co_located_test_calibrator"] = True
    snapshot.config["sources"].append(calibrator)
    parameters = deepcopy(base.goals.get_items()[0].parameters)
    parameters["recording_streams"] = [{"sample_rate_hz": 4e9, "bits_per_sample": 2, "streams": 2,
                                       "representation": "real", "group_fractions": [0., .5, .5, 0., 0., 0., 0.]}]
    horizon = float((scan_count + scan_count // 3) * (10. + service_s) + 4)
    goals, constraints = observation_sequence(source["source_id"], calibrator["source_id"], scan_count=scan_count,
                                    scan_duration_s=10., service_s=service_s, calibration_duration_s=10.,
                                    bands=["GP3"], routine_parameters=parameters,
                                    calibration_parameters=parameters, service_parameters={"additional_power_w": 20.})
    # Учебный reference block имеет точные окна; свободные окна задаются новой
    # версией intent при исследовании L1, без изменений алгоритма расписания.
    start = 0.
    for goal in goals.get_items():
        goal.windows = [TimeWindow(name="reference", start_s=start, end_s=start + goal.duration_s)]
        start += goal.duration_s
    snapshot.horizon_s = horizon
    snapshot.config["soap_payload"]["simulation"]["interval"] = horizon
    snapshot.config["constraints"] = constraints
    snapshot.config["resources"] = demo_resources(horizon)
    snapshot.config["geometry_step_s"] = 5.
    direction = earth_matrix(snapshot.epoch_utc, 0., 0., 0., 0.) @ apparent_direction(
        source["ra_rad"], source["dec_rad"], snapshot.epoch_utc, 0., 0.)
    lon, lat = math.atan2(direction[1], direction[0]), math.asin(direction[2])
    snapshot.config["array_id"] = "synthetic-three-stations"
    snapshot.config["stations"] = [{"station_id": f"synthetic-{i}", "ecef_m": erfa.gd2gc(1, lon + dl, lat + dp, 100.).tolist(),
                                   "bands": ["GP3"], "availability": [[0., horizon]],
                                   "available": True, "min_elevation_deg": 10., "sefd_jy": {"GP3": 2000. + i * 100.},
                                   "provenance": {"synthetic": True}}
                                  for i, (dl, dp) in enumerate(((-.2, -.1), (.1, .1), (.2, -.1)))]
    snapshot.config.pop("science", None)
    snapshot.config["planning_metrics"] = {"action_kinds": ["science_scan"]}
    snapshot.config["objectives"] = [
        {"name": "scheduled_time", "source": "planning", "metric": "scheduled_time_s", "direction": "max", "unit": "s"},
        {"name": "battery_margin", "source": "telemetry", "metric": "battery_reserve_margin_ah", "reduction": "min", "direction": "max", "unit": "Ah"}]
    return ExperimentIntent(name="svlbi-demo", snapshot=snapshot, goals=goals, seed=seed)
