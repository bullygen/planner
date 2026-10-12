"""КРСДБ: трёхсуточный пример на входном OEM с явными учебными допущениями.

Координаты 3C 273 взяты из ICRF3 S/X; ALMA — округлённая позиция площадки.
Поток, стабильность, SEFD, приём downlink на площадке и геометрия крепления
заданы как гипотезы примера. Это не измерения 2031 года и не модель сети EHT.
"""

import math
from copy import deepcopy

import erfa

from mission_planner.plugins.twin.soap_adapter.orbit_files import with_orbit_file
from mission_planner.domain import Goals, ObservationGoal, TimeWindow
from mission_planner.scenarios.data_products import calibration_catalogue
from mission_planner.physics.geometry import unit_direction
from mission_planner.physics.orientation import attitude_for_target
from mission_planner.scenarios.svlbi import demo_intent
from mission_planner.scenarios.svlbi import demo_resources
from mission_planner.scenarios.svlbi import scan_batch


def multiday_demo_intent(orbit_receipt, *, shared_bus_capacity_bps, seed=42):
    """Три science/service/calibration/downlink окна и явное удержание между ними.

    orbit_receipt — результат tutorial 13, включая epoch_utc, target и
    prepared_orbit с SHA256. Нативный шаг 1 s; GDS — 1 s внутри science окна
    и 60 s для одного длинного удержания. L3 всегда пересчитывает полный prefix.
    """
    intent = demo_intent(seed=seed, scan_count=3)
    intent.name = "svlbi-three-day-example"
    scenario, horizon = intent.scenario, 259200.
    scenario.name, scenario.epoch_utc = intent.name, orbit_receipt["epoch_utc"]
    scenario.horizon_s = horizon
    scenario.profile.scheduler = "svlbi_windows"
    config = scenario.config
    from mission_planner.domain.concurrent_resources import positive
    if not positive(shared_bus_capacity_bps):
        from mission_planner.errors import PlannerError
        raise PlannerError('PHYSICAL_INPUT_MISSING', 'Задайте пропускную способность общей шины проекта в bit/s')
    config['concurrent_actions'] = {'compatible_pairs': [
        [kind, 'downlink'] for kind in ('science_scan', 'service_scan', 'calibration_scan', 'slew', 'attitude_hold', 'downlink')],
        'resource_limits': {'brtk_a': {'capacity': 1., 'unit': '1', 'availability_s': [[0., horizon]]},
                            'brtk_b': {'capacity': 1., 'unit': '1', 'availability_s': [[0., horizon]]},
                            'shared_bus': {'capacity': shared_bus_capacity_bps, 'unit': 'bit/s'}}}
    source = {**deepcopy(orbit_receipt["target"]), "frame": "ICRF", "enabled": True,
              "provenance": deepcopy(orbit_receipt["target"])}
    calibrator = {"source_id": "3C273", "frame": "ICRF", "enabled": True, "roles": ["phase"], "priority": 1.,
        "ra_rad": math.radians(15 * (12 + 29/60 + 6.69974190/3600)),
        "dec_rad": math.radians(2 + 3/60 + 8.5981159/3600),
        "provenance": {"coordinates_url": "https://datacenter.iers.org/products/reference-systems/celestial/icrf3/icrf3sx.txt",
                       "catalogue": "ICRF3 S/X", "catalogue_id": "1226+023", "verified_date": "2026-10-09",
                       "quality": "hypothetical example input, not measured future stability"},
        "measurements": {"GP3": {"epoch_utc": scenario.epoch_utc, "flux_jy": 2., "compact_fraction": .9,
            "fractional_variability": .05, "evidence_ref": "synthetic design hypothesis; NOT an ALMA measurement"}}}
    q = attitude_for_target(unit_direction(source["ra_rad"], source["dec_rad"]), [1., 0., 0.], [0., 0., 1.], 0.)
    cq = attitude_for_target(unit_direction(calibrator["ra_rad"], calibrator["dec_rad"]), [1., 0., 0.], [0., 0., 1.], 0.)
    config["sources"] = [source]
    config["orientation"]["reference_axis_body"] = [0., 0., 1.]
    payload = config["soap_payload"]
    payload["simulation"].update(start_time=scenario.epoch_utc.removesuffix("Z"), interval=horizon, step=1., output_step=1.)
    payload["spacecraft"]["quaternion"] = q
    # Предписанная орбита, а не интегрирование повторных сил поверх OEM.
    # Гравитационный и солнечный моменты остаются включёнными.
    payload["forces"].update(gravity_force=False, outer_gravity=False, solar_pressure_force=False)
    config["soap_payload"] = with_orbit_file(payload, orbit_receipt["prepared_orbit"])
    config["resources"], config["soap_timeout_s"] = demo_resources(horizon), 600.
    config["transition"].update(duration_grid_s=[30., 60., 120., 300., 600.], max_native_evaluations=80,
                                 idle_hold_parameters={"additional_power_w": 0.})
    station = {"station_id": "ALMA-site-example", "ecef_m": erfa.gd2gc(1, math.radians(-67.755), math.radians(-23.029), 5000.).tolist(),
        "bands": ["GP3"], "availability": [[0., horizon]],
        "available": True, "min_elevation_deg": 15., "sefd_jy": {"GP3": 2000.},
        "provenance": {"synthetic": True, "coordinates_url": "https://almascience.hq.eso.org/about-alma/alma-site",
                       "altitude_url": "https://almascience.eso.org/documents-and-tools/cycle6/alma-proposers-guide",
                       "position_quality": "rounded site position, not VLBI station solution",
                       "sefd_and_availability": "synthetic example inputs"}}
    config["array_id"] = "ALMA-site-example"
    config["stations"] = [station]
    config["science"]["sky_model"].update(source_id=source["source_id"], pixel_direction_cosine=5e-11,
        provenance={"synthetic": True, "description": "static unit-Jy ring; not measured M87 image"})
    request = {"role": "phase", "bands": ["GP3"], "max_separation_deg": 15., "minimum_flux_jy": {"GP3": 1.},
        "minimum_compactness": .8, "max_fractional_variability": .1, "max_measurement_age_days": 30.,
        "required_station_ids": [station["station_id"]]}
    science_parameters = deepcopy(next(g for g in intent.goals.get_items() if g.kind == "science_scan").parameters)
    for key in ("batch_id", "batch_anchor_goal_id", "service_goal_id", "calibration_goal_id", "scan_index"):
        science_parameters.pop(key, None)
    science_parameters.update(target_quaternion_wxyz=q, additional_power_w=20.)
    cal_parameters = {**deepcopy(science_parameters), "target_quaternion_wxyz": cq, "calibration_request": request}
    hold_parameters = {"soap": {"kind": "stop"}, "target_quaternion_wxyz": q, "pointing_tolerance_rad": 1e-4,
                       "produces_observations": False, "requires_pointing": True, "additional_power_w": 0.}
    # Учебное крепление с осью -X body. Пределы — вход примера, не паспорт ВИРК-М.
    mount = {"mount_to_body_matrix": [[-1., 0., 0.], [0., -1., 0.], [0., 0., 1.]],
        "az_limits_deg": [-180., 180.], "el_limits_deg": [-90., 90.], "ground_min_elevation_deg": 15.,
        "beam_deg": 1., "attitude_knowledge_deg": .01, "rate_knowledge_deg_s": .001,
        "max_direction_rate_deg_s": .25}
    goals, constraints, windows, contracts = Goals(name="three-day-goals"), [], [], []

    def hold(name, start, end):
        goals.add(ObservationGoal(name=name, kind="attitude_hold", target_id=source["source_id"],
            duration_s=end-start, resources=["spacecraft"], windows=[TimeWindow(name=name, start_s=start, end_s=end)],
            parameters=deepcopy(hold_parameters)))
        windows.append({"window_id": name, "start_s": start, "end_s": end, "quantum_s": 60., "goal_ids": [name]})

    previous = 0.
    for day in range(3):
        start, end = 57600. + day * 86400., 61200. + day * 86400.
        hold(f"hold-day-{day}", previous, start)
        batch, rules = scan_batch(source["source_id"], calibrator["source_id"], scan_count=3, scan_duration_s=60., service_s=2.,
            calibration_duration_s=60., window_start_s=start, window_end_s=start+1700., bands=["GP3"],
            routine_parameters=science_parameters, calibration_parameters=cal_parameters,
            service_parameters={"additional_power_w": 20.}, batch_id=f"day-{day}")
        # Три science скана точно заданы как reference; выбор slew и старта
        # калибровки остаётся GDS. Это не результат оптимизации duty cycle.
        cursor = start
        for goal in batch.get_items():
            if goal.kind == "calibration_scan" or goal.parameters.get("services_goal_id", "").endswith("calibration-0"):
                goal.windows = [TimeWindow(name="free-calibration", start_s=cursor, end_s=start+1700.)]
            else:
                goal.windows = [TimeWindow(name="reference", start_s=cursor, end_s=cursor+goal.duration_s)]
                cursor += goal.duration_s
            goals.add(goal)
        constraints.extend(rules)
        contracts.append([cursor+2., start+1700.])
        from mission_planner.scenarios.spacecraft_downlink import paired_downlinks
        link = {'station_ecef_m': station['ecef_m'], 'mount': mount}
        links = paired_downlinks(f'downlink-day-{day}', start_s=start+1800., end_s=end,
            ground_links=[link, link], group_fractions=[0., .5, .5, 0., 0., 0., 0.],
            additional_power_w=[25., 25.], bus_resource='shared_bus')
        # Общая шина обслуживает и запись science, и чтение на БРТК.
        from mission_planner.scenarios.spacecraft_downlink import apply_recording_bus
        for goal in batch.get_items():
            apply_recording_bus(goals.get(goal.name), 'shared_bus')
        for goal in links.get_items():
            goal.parameters['provenance'] = {'synthetic': True,
                'description': 'hypothetical ALMA receiver, BRTK availability and 25 W/channel; user-provided shared bus capacity'}
            goals.add(goal)
        body_hold = f'downlink-hold-day-{day}'
        goals.add(ObservationGoal(name=body_hold, kind='attitude_hold', target_id=source['source_id'], duration_s=1800.,
            resources=['spacecraft'], windows=[TimeWindow(name=body_hold, start_s=start+1800., end_s=end)],
            parameters=deepcopy(hold_parameters)))
        windows.append({"window_id": f"science-day-{day}", "start_s": start, "end_s": end, "quantum_s": 1.,
                        "goal_ids": [g.name for g in batch.get_items()] + [g.name for g in links.get_items()] + [body_hold]})
        previous = end
    hold("final-hold", previous, horizon)
    config["svlbi_calibration"] = {"catalogue": calibration_catalogue(name="ICRF3-coordinates-hypothetical-quality", sources=[calibrator]).to_dict(),
        "contracts": {calibrator["source_id"]: {"duration_s": 60., "windows_s": contracts, "roll_rad": 0.,
            "pointing_tolerance_rad": 1e-4, "additional_power_w": 20., "bands": ["GP3"],
            "recording_streams": deepcopy(science_parameters["recording_streams"]), "provenance": {"synthetic": True}}},
        "selection_order": ["slew_s"], "max_combinations": 1}
    config["constraints"], config["session_windows"] = constraints, windows
    config["description"] = "3-day native integration: real OEM/ICRF3 positions, hypothetical instruments and calibration quality"
    intent.goals = goals
    return intent
