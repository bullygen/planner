"""Historical synthetic inputs used only for numerical regression."""

import math

from copy import deepcopy

from planner.domain import TimeWindow


from tests.planner.fixtures.power_inputs import reference_solar_array

def demo_resources(horizon_s):
    """Учебные коэффициенты отдельно от неутверждённой аппаратной схемы SSD/formatter."""
    return {
        "provenance": {"kind": "synthetic_fixture", "flight_validated": False},
        "battery": {"initial_charge_ah": 60., "capacity_ah": 70., "reserve_ah": 20., "critical_ah": 10.,
                    "bus_voltage_v": 28., "charge_efficiency": .95, "discharge_efficiency": .95},
        "storage": {"capacity_bytes": [52.8e12] * 7, "initial_used_bytes": [0.] * 7,
                    "mapping": {"GP2": [0], "GP3": [1, 2], "GP4": [3, 4], "GP5": [5, 6]},
                    "mapping_status": "unconfirmed_scenario_input", "capacity_unit": "decimal_TB"},
        "formatter": {"idle_power_w": 40., "component_unit_power_w": {"SSD": 11., "FPGA": 80., "ADC": 5., "processor_power": 40.},
                      "component_counts_by_mode": {}},
        # Панели следят за Солнцем без затенения; КПД доставки 1 — учебный вход.
        "solar_array": reference_solar_array(bus_efficiency=1.),
        "base_power_w": [{"start_s": 0., "end_s": horizon_s, "value": 700.}],
        "thermal": {"initial_temperature_k": 290., "heat_capacity_j_k": 2e5, "emissivity": .8,
                    "radiator_area_m2": 5., "sink_temperature_k": 3., "external_heat_w": 100.,
                    "electrical_heat_fraction": 1., "min_temperature_k": 200., "max_temperature_k": 330.,
                    "tolerance_k": 1e-6, "max_step_s": 10.},
        "initial_propellant_kg": 100., "propellant_reserve_kg": 10., "cryocooler_available": True,
        "integration_step_s": 5.,
    }

def catalogue_demo_intent(*, seed=42):
    """КРСДБ: синтетические измерения, два отдельных калибратора и отвергнутый третий.

    Короткая интеграционная задача; не каталог ALMA и не параметры реальных AGN.
    Окна науки фиксированы, обслуживание/калибровку размещает GDS с native slew.
    """
    from planner.plugins.science.data_products import calibration_catalogue

    intent = demo_intent(seed=seed, scan_count=3)
    scenario, horizon = intent.scenario, 180.
    scenario.horizon_s = horizon
    for station in scenario.config['stations']:
        station['availability'] = [[0., horizon]]
    scenario.config["soap_payload"]["simulation"]["interval"] = horizon
    scenario.config["resources"] = demo_resources(horizon)
    scenario.config["orientation"]["reference_axis_body"] = [0., 0., 1.]
    source = scenario.config["sources"][0]
    scenario.config["sources"] = [source]
    sources, contracts = [], {}
    for sid, offset, variability in (("synthetic-near", .001, .01), ("synthetic-far", .003, .02),
                                     ("synthetic-variable", .0001, .5)):
        calibrator = dict(deepcopy(source), source_id=sid, ra_rad=(source["ra_rad"] + offset) % (2 * math.pi),
            roles=["phase"], priority=1., measurements={"GP3": {"epoch_utc": scenario.epoch_utc,
                "evidence_ref": "synthetic integration fixture; no measured sky source",
                "flux_jy": 2., "compact_fraction": .95, "fractional_variability": variability}})
        sources.append(calibrator)
    calibration = next(g for g in intent.goals.get_items() if g.kind == "calibration_scan")
    calibration.windows = [TimeWindow(name="free-calibration", start_s=38., end_s=horizon - 2.)]
    service = intent.goals.get(calibration.parameters["service_goal_id"])
    service.windows = [TimeWindow(name="free-service", start_s=36., end_s=horizon - 12.)]
    request = {"role": "phase", "bands": ["GP3"], "max_separation_deg": 1., "minimum_flux_jy": {"GP3": 1.},
        "minimum_compactness": .8, "max_fractional_variability": .1, "max_measurement_age_days": 30.,
        "required_station_ids": [s["station_id"] for s in scenario.config["stations"]]}
    calibration.parameters["calibration_request"] = request
    for candidate in sources:
        contracts[candidate["source_id"]] = {"duration_s": 10., "windows_s": [[38., horizon - 2.]],
            "roll_rad": 0., "pointing_tolerance_rad": 1e-4, "additional_power_w": 20., "bands": ["GP3"],
            "recording_streams": deepcopy(calibration.parameters["recording_streams"]), "provenance": {"synthetic": True}}
    scenario.config["svlbi_calibration"] = {"catalogue": calibration_catalogue(name="synthetic-svlbi-calibrators", sources=sources).to_dict(),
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
    from tests.planner.fixtures.spacecraft import demo_intent as spacecraft_demo

    base = spacecraft_demo(seed=seed, exposure_s=10., scan_count=1)
    scenario = base.scenario
    from planner.plugins.scheduler.spacecraft.goal_references import goal_reference_fields
    scenario.scenario, scenario.name = "svlbi", "svlbi-demo"
    scenario.goal_reference_fields = goal_reference_fields("svlbi")
    scenario.profile = EngineProfile(name="svlbi", twin="soap")
    source = scenario.config["sources"][0]
    source["source_id"] = "synthetic-image-source"
    calibrator = deepcopy(source)
    calibrator["source_id"] = "synthetic-calibrator"
    calibrator["provenance"]["co_located_test_calibrator"] = True
    scenario.config["sources"].append(calibrator)
    parameters = deepcopy(base.goals.get_items()[0].parameters)
    parameters["recording_streams"] = [{"sample_rate_hz": 4e9, "bits_per_sample": 2, "streams": 2,
                                       "representation": "real", "group_fractions": [0., .5, .5, 0., 0., 0., 0.]}]
    horizon = float((scan_count + scan_count // 3) * (10. + service_s) + 4)
    goals, constraints = scan_batch(source["source_id"], calibrator["source_id"], scan_count=scan_count,
                                    scan_duration_s=10., service_s=service_s, calibration_duration_s=10.,
                                    window_start_s=0., window_end_s=horizon - 2., bands=["GP3"], routine_parameters=parameters,
                                    calibration_parameters=parameters, service_parameters={"additional_power_w": 20.})
    # Учебный reference block имеет точные окна; свободные окна задаются новой
    # версией intent при исследовании L1, без изменений алгоритма расписания.
    start = 0.
    for goal in goals.get_items():
        goal.windows = [TimeWindow(name="reference", start_s=start, end_s=start + goal.duration_s)]
        start += goal.duration_s
    scenario.horizon_s = horizon
    scenario.config["soap_payload"]["simulation"]["interval"] = horizon
    scenario.config["constraints"] = constraints
    scenario.config["resources"] = demo_resources(horizon)
    scenario.config["geometry_step_s"] = 5.
    direction = earth_matrix(scenario.epoch_utc, 0., 0., 0., 0.) @ apparent_direction(
        source["ra_rad"], source["dec_rad"], scenario.epoch_utc, 0., 0.)
    lon, lat = math.atan2(direction[1], direction[0]), math.asin(direction[2])
    scenario.config["array_id"] = "synthetic-three-stations"
    scenario.config["stations"] = [{"station_id": f"synthetic-{i}", "ecef_m": erfa.gd2gc(1, lon + dl, lat + dp, 100.).tolist(),
                                   "bands": ["GP3"], "availability": [[0., horizon]],
                                   "available": True, "min_elevation_deg": 10., "sefd_jy": {"GP3": 2000. + i * 100.},
                                   "provenance": {"synthetic": True}}
                                  for i, (dl, dp) in enumerate(((-.2, -.1), (.1, .1), (.2, -.1)))]
    scenario.config.pop("science", None)
    scenario.config["planning_metrics"] = {"action_kinds": ["science_scan"]}
    scenario.config["objectives"] = [
        {"name": "scheduled_time", "source": "planning", "metric": "scheduled_time_s", "direction": "max", "unit": "s"},
        {"name": "battery_margin", "source": "telemetry", "metric": "battery_reserve_margin_ah", "reduction": "min", "direction": "max", "unit": "Ah"}]
    return ExperimentIntent(name="svlbi-demo", scenario=scenario, goals=goals, seed=seed)

from tests.planner.fixtures.scan_sequences import scan_batch

__test__ = False
