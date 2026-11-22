"""Общее расписание: бортовое наблюдение, передача и научный скан приёмной сети.

--run включает один GDS и настоящие модели SOAP/антенн. Параметры учебные;
постоянный срок транспорта задан явно, RF-бюджет и научный L4 выключены.
"""

import argparse
from planner.client.project_inputs import apply_input_versions, preparation_context, write_prepared_inputs
import json
from pathlib import Path
import math
from copy import deepcopy
import erfa
import numpy as np
from planner import MissionPlanner
from planner.domain import EngineProfile, ExperimentIntent, Goals, MissionProject, ScenarioSnapshot
from planner.physics.astrometry.geometry import earth_matrix, eop_values
from planner.plugins.experiment.experiment_system import system_product
from planner.plugins.parameters import ParameterRegistry, registry_product
from planner.plugins.experiment.antenna.instruments import attach_observing_instrument as attach_ground_instrument
from planner.plugins.experiment.antenna.system_transfers import attach_ground_receiver
from planner.plugins.parameter_passports import attach_passport
from planner.plugins.experiment.spacecraft.system_transfers import attach_downlink_transmitter
from planner.plugins.experiment.composition import compose_experiment
from planner.plugins.experiment.spacecraft.system_program import attach_observing_instrument


def soap_configuration(*, interval_s=5.0, step_s=1.0, output_step_s=1.0):
    """Физический вход этого примера: все параметры аппарата заданы здесь.

    Это контрольные инженерные числа, а не подтверждённый паспорт аппарата.
    Заменяйте начальное состояние, массу, геометрию и приводы согласованно.
    Внешние файлы ниже содержат научные таблицы; конфигурация аппарата из них
    не загружается. SoapAdapter проверяет наличие файлов в своей папке Files.
    """
    return {
        # UTC; interval — горизонт физического расчёта, step — шаг интегратора,
        # output_step — период сохранения телеметрии. Все три величины в секундах.
        # Шаг L2 задаётся отдельно: он не заменяет шаг интегрирования SOAP.
        "simulation": {
            "start_time": "2014-08-23T08:29:43.000",
            "interval": interval_s,
            "step": step_s,
            "output_step": output_step_s,
            "input_statistics": False,
        },
        "spacecraft": {
            # Геоцентрическое инерциальное состояние: x,y,z в km; vx,vy,vz в km/s.
            "state_vector": [-81992.508, 284161.026, -51280.062, -0.412511, 0.287488, 0.34501],
            # Начальная ориентация корпуса: кватернион [w,x,y,z], единичная норма.
            # Программа наблюдений ниже может явно заменить его наведением на цель.
            "quaternion": [0.1260455, -0.933031, 0.2089708, 0.2643803],
            "angular_velocity": [0.0, 0.0, 0.0],  # rad/s в осях корпуса.
            "inertia_tensor": [15560.0, 17560.0, 20560.0],  # Главные моменты, kg*m^2.
            "mass": 3236.0,  # Масса расчётного тела, kg; не масса отдельного прибора.
        },
        "geometry": {
            # Плоские поверхности в осях корпуса: центры в m относительно центра
            # масс, единичные нормали, площади в m^2. Оптические коэффициенты
            # reflectivity/specularity безразмерны и не являются КПД батареи.
            "polygons": {
                "count": 3,
                "parameters": [
                    {
                        "position": [-1.025, 0.0, 0.0],
                        "normal": [-1.0, 0.0, 0.0],
                        "area": 6.4,
                        "reflectivity": 0.8656,
                        "specularity": 0.134,
                    },
                    {
                        "position": [0.0, 0.0, 1.265],
                        "normal": [0.0, 0.0, 1.0],
                        "area": 5.2,
                        "reflectivity": 0.8656,
                        "specularity": 0.134,
                    },
                    {
                        "position": [0.0, 0.0, 2.931],
                        "normal": [-1.0, 0.0, 0.0],
                        "area": 21.7,
                        "reflectivity": 0.8656,
                        "specularity": 0.134,
                    },
                ],
            },
            # Две панели: rai задаёт ось поворота SOAP (0=X, 1=Y, 2=Z; -1=неподвижна).
            # Это геометрия для сил/моментов излучения. Электрический баланс
            # определяется отдельными, явно заданными параметрами resources.
            "solar_panels": {
                "count": 2,
                "parameters": [
                    {
                        "position": [0.0, y, 0.0],
                        "normal": [-1.0, 0.0, 0.0],
                        "area": 14.86,
                        "reflectivity": 0.09,
                        "specularity": 1.0,
                        "rai": 1,
                    }
                    for y in (-4.89, 4.89)
                ],
            },
        },
        "control_systems": {
            # Одна запись parameters описывает пирамиду из четырёх маховиков.
            # Углы установки — deg; инерция ротора — kg*m^2; масса — kg.
            "reaction_wheels": {
                "count": 4,
                "parameters": [
                    {
                        "location": [0.0, 0.0, 0.0],
                        "angles": [30.0, -90.0],
                        "inertia": [0.013, 0.013, 0.02388],
                        "mass": 5.0,
                        "initial_speed": [0.0, 0.0, 0.0, 0.0],  # Четыре скорости, rad/s.
                        "speed_limit": 6280.0,  # rad/s; предел момента H=Izz*speed_limit.
                        "pyramid_apex": "X",
                        # dH/dt при разгрузке и разгоне: N*m, несмотря на название *_speed.
                        # Ноль не означает выключение привода; задавайте параметры явно.
                        "dump_speed": 100.0,
                        "acc_speed": 1.0,
                    }
                ],
            },
            "control_order": {"first": "r", "second": "0"},  # Маховики; второй орган выключен.
        },
        # Команды stop/scan/slew/dump задаются программой опыта отдельно.
        "attitude_modes": {},
        "forces": {
            "gravity_force": True,
            "outer_gravity": True,
            "solar_pressure_force": True,
            "gravity_torque": True,
            "solar_pressure_torque": True,
            "magnetic_torque": False,
        },
        # Штатные имена таблиц установленного SOAP: поле Земли, ориентация Земли,
        # секунды координации, эфемериды, гравитационные константы и магнитное поле.
        "filenames": {
            "egm_path": "EGM2008.dat",
            "eop_path": "eop.txt",
            "tls_path": "naif0012.tls",
            "eph_path": "de440.bsp",
            "gm_path": "gm_de440.tpc",
            "igrf_path": "2015_2020_2025_igrf.dat",
        },
    }


def build_spacecraft_input(*, seed=42, exposure_s=1200.0, scan_count=2):
    """Рабочий SOAP sandbox; exposure<1200 — только короткая интеграционная проверка.

    Цели этого короткого опыта используют одно выбранное направление.
    Параметры аппарата, источника и длительности заданы ниже явно.
    """
    import math
    import numpy as np
    from planner.plugins.scheduler.spacecraft.goal_references import goal_reference_fields
    from planner.domain import Goals, ObservationGoal, TimeWindow
    from planner.errors import PlannerError
    from astropy.coordinates import get_body_barycentric
    from scipy.optimize import minimize
    from planner.domain import EngineProfile, ExperimentIntent, ScenarioSnapshot
    from planner.physics.astrometry.geometry import times
    from planner.physics.spacecraft.orientation import attitude_for_target
    from planner.physics.spacecraft.orientation import normalized

    if scan_count < 1 or exposure_s < 2:
        raise PlannerError("DEMO_CONFIG_INVALID", "Нужны хотя бы одна цель и экспозиция ≥2 s")
    payload = soap_configuration()
    epoch = payload["simulation"]["start_time"] + "Z"
    instant = times(epoch, 0.0, 0.0)
    position = np.array(payload["spacecraft"]["state_vector"][:3]) * 1000.0
    earth = get_body_barycentric("earth", instant)
    anti = [normalized(position)]
    for body in ("sun", "moon"):
        anti.append(-normalized((get_body_barycentric(body, instant) - earth).xyz.to_value("m") - position))
    anti = np.asarray(anti)
    center = minimize(
        lambda x: -x[3],
        [*normalized(anti.sum(axis=0)), 0.0],
        method="SLSQP",
        constraints=[
            {"type": "ineq", "fun": lambda x: 1.0 - x[:3] @ x[:3]},
            {"type": "ineq", "fun": lambda x: anti @ x[:3] - x[3]},
        ],
        options={"ftol": 1e-12, "maxiter": 100},
    )
    direction = normalized(center.x[:3])
    if not center.success or np.min(anti @ direction) < math.cos(math.radians(79.95)):
        raise PlannerError(
            "DEMO_GEOMETRY_UNAVAILABLE", "Учебная эпоха не даёт общего допустимого направления"
        )
    quaternion = attitude_for_target(direction, [1.0, 0.0, 0.0], [0.0, 0.0, 1.0], 0.0)
    payload["spacecraft"]["quaternion"] = quaternion
    payload["simulation"]["step"] = 0.5
    payload["simulation"]["output_step"] = 1.0
    horizon = float(scan_count * (exposure_s + 2) + 2)
    payload["simulation"]["interval"] = horizon

    config = {
        "description": "SOAP integration sandbox; не flight acceptance и не годовая программа",
        # Имена радиоканалов и их RF/IF границы заданы в этом опыте явно.
        # RF в GHz; максимальная мгновенная полоса в Hz, не частота отсчётов.
        "receiver_bands": {name: {'rf_range_ghz': list(limits), 'max_bandwidth_hz': 4e9} for name, limits in [('GP2', (33., 50.)), ('GP3', (84., 116.)), ('GP4', (211., 275.)), ('GP5', (300., 373.))]},
        "sources": [
            {
                "source_id": "synthetic-point",
                "ra_rad": math.atan2(direction[1], direction[0]) % (2 * math.pi),
                "dec_rad": math.asin(direction[2]),
                "frame": "ICRF",
                "enabled": True,
                "provenance": {"synthetic": True},
            }
        ],
        "soap_payload": payload,
        "soap_timeout_s": 120.0,
        "wheel_momentum_limits_nms": [6280.0 * 0.02388] * 4,
        "resources": resource_inputs(horizon),
        "eop": {"xp_rad": 0.0, "yp_rad": 0.0, "dut1_s": 0.0},
        "orientation": {
            "frame": "geometric_ICRF",
            "ephemeris": "astropy_builtin",
            "telescope_axis_body": [1.0, 0.0, 0.0],
            "max_anti_body_angle_deg": {"Sun": 80.0, "Earth": 80.0, "Moon": 80.0},
            "shield_face_constraints": [],
            "safety_buffer_deg": 0.05,
            "provenance": {"synthetic": True, "shield_geometry_confirmed": False},
        },
        "transition": {
            "duration_grid_s": [10.0, 30.0, 60.0, 120.0],
            "angular_rate_tolerance_rad_s": 1e-05,
            "max_native_evaluations": 100,
            "routine_parameters": {"additional_power_w": 0.0},
        },
        "gds": {"iterations": 30, "restarts": 1, "repair_steps": 20},
        "constraints": [],
        "planning_metrics": {"action_kinds": ["point"]},
        "objectives": [
            {
                "name": "scheduled_time",
                "source": "planning",
                "metric": "scheduled_time_s",
                "direction": "max",
                "unit": "s",
            },
            {
                "name": "battery_margin",
                "source": "telemetry",
                "metric": "battery_reserve_margin_ah",
                "reduction": "min",
                "direction": "max",
                "unit": "Ah",
            },
        ],
    }
    scenario = ScenarioSnapshot(
        frame="ICRF",
        goal_reference_fields=goal_reference_fields("spacecraft"),
        name="spacecraft-demo",
        scenario="spacecraft",
        epoch_utc=epoch,
        horizon_s=horizon,
        time_quantum_s=1.0,
        seed=seed,
        config=config,
        sandbox=True,
        profile=EngineProfile(name="spacecraft", twin="soap"),
    )
    goals = Goals(name="spacecraft-demo-goals")
    for index in range(scan_count):
        start = float(2 + index * (exposure_s + 2))
        goals.add(
            ObservationGoal(
                name=f"point-{index}",
                target_id="synthetic-point",
                kind="point",
                duration_s=float(exposure_s),
                resources=["spacecraft"],
                windows=[TimeWindow(name="window", start_s=start, end_s=start + exposure_s)],
                parameters={
                    "soap": {"kind": "stop"},
                    "target_quaternion_wxyz": quaternion,
                    "pointing_tolerance_rad": 0.0001,
                    "produces_observations": True,
                    "scientific_value": 1.0,
                    "urgency": 0.0,
                    "partial_science_allowed": False,
                },
            )
        )
    return ExperimentIntent(name="spacecraft-demo", scenario=scenario, goals=goals, seed=seed)


# Ресурсная модель ниже дополняет SOAP, а не заменяет его динамику:
# battery: заряд/ёмкость/резерв в Ah, напряжение в V, КПД безразмерны;
# storage: ёмкости в byte, mapping связывает полосы приёмников с накопителями;
# formatter/base_power_w: мощности в W; числа здесь — явные допущения примера;
# solar_array: эффективная электрическая площадь 8.17 m^2 задана отдельно
# от геометрических панелей SOAP; для своего аппарата согласуйте эти входы.
# thermal: температуры K, теплоёмкость J/K, площадь радиатора m^2, потоки W;
# initial_propellant_kg/propellant_reserve_kg: начальная масса и резерв топлива.
def resource_inputs(horizon_s):
    """Учебные коэффициенты отдельно от неутверждённой аппаратной схемы SSD/formatter."""
    return {
        "provenance": {"kind": "synthetic_fixture", "flight_validated": False},
        "battery": {
            "initial_charge_ah": 60.0,
            "capacity_ah": 70.0,
            "reserve_ah": 20.0,
            "critical_ah": 10.0,
            "bus_voltage_v": 28.0,
            "charge_efficiency": 0.95,
            "discharge_efficiency": 0.95,
        },
        "storage": {
            "capacity_bytes": [52800000000000.0] * 7,
            "initial_used_bytes": [0.0] * 7,
            "mapping": {"GP2": [0], "GP3": [1, 2], "GP4": [3, 4], "GP5": [5, 6]},
            "mapping_status": "unconfirmed_scenario_input",
            "capacity_unit": "decimal_TB",
        },
        "formatter": {
            "receiver_groups": ["GP2", "GP3", "GP4", "GP5"],
            "idle_power_w": 40.0,
            "component_unit_power_w": {"SSD": 11.0, "FPGA": 80.0, "ADC": 5.0, "processor_power": 40.0},
            "component_counts_by_mode": {},
        },
        "solar_array": {
            "area_m2": 8.17,
            "efficiency_bol": 0.268,
            "degradation_fraction": 0.30,
            "bus_efficiency": 1.0,
            "solar_irradiance_w_m2": 1361.0,
            "illumination_model": "sun_tracking_unshadowed",
            "source": "explicit_tutorial_inputs",
            "flight_value_confirmed": False,
        },
        "base_power_w": [{"start_s": 0.0, "end_s": horizon_s, "value": 700.0}],
        "thermal": {
            "initial_temperature_k": 290.0,
            "heat_capacity_j_k": 200000.0,
            "emissivity": 0.8,
            "radiator_area_m2": 5.0,
            "sink_temperature_k": 3.0,
            "external_heat_w": 100.0,
            "electrical_heat_fraction": 1.0,
            "min_temperature_k": 200.0,
            "max_temperature_k": 330.0,
            "tolerance_k": 1e-06,
            "max_step_s": 10.0,
        },
        "initial_propellant_kg": 100.0,
        "propellant_reserve_kg": 10.0,
        "cryocooler_available": True,
        "cryogenic_receiver_groups": ["GP4", "GP5"],  # Явная зависимость этих каналов от охлаждения.
        "integration_step_s": 5.0,
    }


def make_observing_system():
    """Подготовить один носитель, приёмник и новое наблюдение без запуска SOAP."""
    source = build_spacecraft_input(exposure_s=3.0, scan_count=1)
    source.goals = Goals(name="no-observation-program")
    target = source.scenario.config["sources"][0]
    target.update(mode="point", priority=1.0, scientific_value=1.0, urgency=0.0)
    contract = {
        "roll_rad": 0.0,
        "pointing_tolerance_rad": 0.0001,
        "partial_science_allowed": False,
        "instrument": {
            "name": "synthetic-receiver",
            "provenance": {"synthetic": True},
            "exclusive_resources": ["receiver"],
            "additional_power_w": 2.0,
            "bands": ["GP2"],
            "recording_streams": [
                {
                    "sample_rate_hz": 1000.0,
                    "bits_per_sample": 2,
                    "streams": 1,
                    "representation": "real",
                    "group_fractions": [1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
                }
            ],
        },
    }
    source = attach_observing_instrument(
        source,
        instrument_id="receiver",
        title="Учебный приёмник",
        position_m=[0.0, 0.0, 0.0],
        quaternion_wxyz=[1.0, 0.0, 0.0, 0.0],
        observation_contract=contract,
    )
    source.name = "spacecraft-conditions"
    project = MissionProject(name="mounted-instrument")
    project.add_item(source)
    system = compose_experiment(
        "observing-program",
        system_id="spacecraft-observatory",
        epoch_utc=source.scenario.epoch_utc,
        horizon_s=source.scenario.horizon_s,
        components=[
            {"id": "body", "title": "Учебный аппарат", "kind": "spacecraft", "roles": ["carrier"]},
            {"id": "receiver", "title": "Приёмник", "kind": "receiver", "roles": ["instrument"]},
            {"id": "target", "title": "Учебный источник", "kind": "sky_source", "roles": ["target"]},
        ],
        model_bindings=[
            {"component_id": "body", "input_ref": source.name, "object_id": "spacecraft"},
            {"component_id": "receiver", "input_ref": source.name, "object_id": "instrument:receiver"},
            {
                "component_id": "target",
                "input_ref": source.name,
                "object_id": "source:" + target["source_id"],
            },
        ],
        mounts=[
            {
                "instrument_id": "receiver",
                "carrier_id": "body",
                "position_m": [0.0, 0.0, 0.0],
                "quaternion_wxyz": [1.0, 0.0, 0.0, 0.0],
            }
        ],
        observations=[
            {
                "id": "record-signal",
                "target_id": "target",
                "instrument_ids": ["receiver"],
                "window_s": [3.0, 5.0],
                "duration_s": 2.0,
            }
        ],
    )
    project.add_item(system)
    return (MissionPlanner(project), system)


def make_experiment(*, latency_s=1.0, deadline_s=6.0, science_start_s=6.0):
    """Собрать один опыт, сохраняя три состояния наземных антенн и одно состояние КА."""
    old_planner, original = make_observing_system()
    definition = deepcopy(original.data)
    source = old_planner.project.get_item(definition["model_bindings"][0]["input_ref"])
    scene = source.scenario
    rotation = earth_matrix(scene.epoch_utc, 0.0, *eop_values(scene.config))
    position = np.array(scene.config["soap_payload"]["spacecraft"]["state_vector"][:3]) * 1000.0
    terrestrial = rotation @ position
    longitude = math.atan2(terrestrial[1], terrestrial[0]) - 0.4
    latitude = max(-1.2, min(1.2, math.atan2(terrestrial[2], math.hypot(*terrestrial[:2])) - 0.15))
    xyz = erfa.gd2gc(1, longitude, latitude, 0.0)
    direction = position - rotation.T @ xyz
    direction /= np.linalg.norm(direction)
    target = {
        "source_id": "ground-star",
        "frame": "ICRF",
        "ra_rad": math.atan2(direction[1], direction[0]) % (2 * math.pi),
        "dec_rad": math.asin(direction[2]),
    }
    from planner.physics.antenna.antenna import az_el

    station = {
        "station_id": "ground-a",
        "ecef_m": xyz.tolist(),
        "az_limits_deg": [-180.0, 540.0],
        "el_limits_deg": [5.0, 90.0],
        "min_elevation_deg": 10.0,
        "max_az_speed_deg_s": 10.0,
        "max_el_speed_deg_s": 10.0,
        "az_acceleration_deg_s2": 5.0,
        "el_acceleration_deg_s2": 5.0,
        "settle_s": 0.1,
        "visibility_numerics": {"angular_speed_bound_rad_s": 0.01},
    }
    azimuth, elevation = az_el(target, station, scene.epoch_utc, 0.0, eop_values(scene.config))
    station["initial_state"] = {"az_deg": azimuth, "el_deg": elevation}
    stations = [{**deepcopy(station), "station_id": name} for name in ("ground-a", "ground-b", "ground-c")]
    ground = ExperimentIntent(
        name="ground-network",
        goals=Goals(name="empty"),
        scenario=ScenarioSnapshot(
            name="ground-conditions",
            scenario="antennaarray",
            epoch_utc=scene.epoch_utc,
            horizon_s=scene.horizon_s,
            time_quantum_s=1.0,
            sandbox=True,
            profile=EngineProfile(name="ground", twin="antenna"),
            config={
                "stations": stations,
                "sources": [target],
                "eop": deepcopy(scene.config["eop"]),
                "minimum_stations_per_science_scan": 3,
                "scan_duration_range_s": [1.0, 3.0],
                "geometry_step_s": 0.5,
            },
        ),
    )
    ground = attach_ground_receiver(
        ground,
        station_id="ground-a",
        capacity_bps=2000.0,
        capacity_source="Учебная цифровая ёмкость; без RF-бюджета",
    )
    mount = {
        "mount_to_body_matrix": np.eye(3).tolist(),
        "az_limits_deg": [-360.0, 360.0],
        "el_limits_deg": [-90.0, 90.0],
        "ground_min_elevation_deg": 10.0,
        "beam_deg": 2.0,
        "attitude_knowledge_deg": 0.01,
        "rate_knowledge_deg_s": 0.001,
        "max_direction_rate_deg_s": 0.25,
    }
    source = attach_downlink_transmitter(
        source,
        transmitter_id="radio",
        title="Учебный передатчик",
        channel_id="a",
        rate_bps=2000.0,
        additional_power_w=2.0,
        group_fractions=[1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
        mount=mount,
        capacity_source="Учебный цифровой поток",
    )
    registry = ParameterRegistry.from_dict(
        {
            "schema_version": "parameter-registry-1.0",
            "registry_id": "transport",
            "configuration_id": "joint-example",
            "revision": 1,
            "model_fidelity": "parameter_only",
            "validity_scope": "structural",
            "parameters": [
                {
                    "parameter_id": "latency",
                    "label": "Заданный срок транспорта",
                    "quantity": "time",
                    "unit": "s",
                    "value": latency_s,
                    "parameter_bounds": [0.0, 100.0],
                    "source_kind": "synthetic",
                    "calibration_status": "not_calibrated",
                    "coverage": ["joint-example"],
                    "model_assumptions": ["Constant logical transport latency; not propagation solver"],
                    "source_url_or_ref": "declared_in_this_example",
                    "retrieval_date": "2026-01-01",
                    "unknown_reason": None,
                }
            ],
        }
    )
    source = attach_passport(source, registry_product(registry))
    source.name = "transmitting-spacecraft"
    source.scenario.config["resources"]["storage"]["delivery_clock"] = {
        "model": "common_receiver_constant_delay",
        "receiver_id": "ground-a",
        "latency_parameter": "latency",
    }
    for binding in definition["model_bindings"]:
        binding["input_ref"] = source.name
    definition["components"].append(
        {"id": "radio", "title": "Передатчик", "kind": "radio", "roles": ["transmitter"]}
    )
    definition["model_bindings"].append(
        {"component_id": "radio", "input_ref": source.name, "object_id": "transmitter:radio"}
    )
    definition["mounts"].append(
        {
            "instrument_id": "radio",
            "carrier_id": "body",
            "position_m": [0.0, 0.0, 0.0],
            "quaternion_wxyz": [1.0, 0.0, 0.0, 0.0],
        }
    )
    for item in stations:
        name = item["station_id"]
        feed = "feed-" + name
        position = [0.0, 0.0, 0.0]
        rotation = [1.0, 0.0, 0.0, 0.0]
        ground = attach_ground_instrument(ground, instrument_id=feed, title="Приёмник " + name,
            carrier_id=name, position_m=position, quaternion_wxyz=rotation,
            observation_contract={"available": True, "unavailable": [], "exclusive_resources": ["front-end"]})
        definition["components"].extend([
            {"id": name, "title": name, "kind": "antenna", "roles": ["carrier", *(["receiver"] if name == "ground-a" else [])]},
            {"id": feed, "title": "Приёмник " + name, "kind": "receiver", "roles": ["instrument"]},
        ])
        definition["model_bindings"].extend([
            {"component_id": name, "input_ref": ground.name, "object_id": "station:" + name},
            {"component_id": feed, "input_ref": ground.name, "object_id": "instrument:" + feed},
        ])
        definition["mounts"].append({"instrument_id": feed, "carrier_id": name,
                                     "position_m": position, "quaternion_wxyz": rotation})
    definition["components"].append(
        {"id": "ground-star", "title": "Цель наземного скана", "kind": "sky_source", "roles": ["target"]}
    )
    definition["model_bindings"].append(
        {"component_id": "ground-star", "input_ref": ground.name, "object_id": "source:ground-star"}
    )
    definition["observations"].append(
        {
            "id": "ground-scan",
            "target_id": "ground-star",
            "instrument_ids": ["feed-" + row["station_id"] for row in stations],
            "window_s": [science_start_s, science_start_s + 1.0],
            "duration_s": 1.0,
        }
    )
    definition["connections"] = [{"id": "downlink", "transmitter_id": "radio", "receiver_id": "ground-a"}]
    definition["transfers"] = [
        {
            "id": "deliver-recording",
            "connection_id": "downlink",
            "observation_ids": ["record-signal"],
            "instrument_ids": ["receiver"],
            "window_s": [3.0, 6.0],
            "duration_s": 2.0,
            "deadline_s": deadline_s,
        }
    ]
    definition["objectives"] = [
        {
            "name": "exposure",
            "metric": "scheduled_time_s",
            "source": "planning",
            "direction": "max",
            "unit": "s",
        }
    ]
    definition["planning"] = {
        "max_checks": 6,
        "max_grid_cells": 100,
        "iterations": 8,
        "restarts": 1,
        "repair_steps": 8,
    }
    definition["system_id"] = "common-downlink"
    system = system_product("joint-experiment", definition)
    project = MissionProject(name="joint-downlink")
    for item in (source, ground, system):
        project.add_item(item)
    return (MissionPlanner(project), system)


def prepare_pointing(craft, ground, duration_s, number):
    """Начать с другого направления, развернуть корпус SOAP и независимо навести двухосную антенну связи."""
    from planner.physics.spacecraft.orientation import attitude_for_target
    from planner.domain import ObservationGoal, TimeWindow
    from planner.physics.spacecraft.orientation import virk_geometry_batch

    scene = craft.scenario
    config = scene.config
    body = config["soap_payload"]["spacecraft"]
    target_q = list(body["quaternion"])
    sky = config["sources"][0]
    ra, dec = sky["ra_rad"] + math.radians(.25 if number == 1 else .18), sky["dec_rad"]
    direction = [math.cos(dec)*math.cos(ra), math.cos(dec)*math.sin(ra), math.sin(dec)]
    body["quaternion"] = attitude_for_target(direction, [1.,0.,0.], [0.,0.,1.], 0.)
    config["transition"]["idle_hold_parameters"] = {"additional_power_w":0.}
    command = ObservationGoal(name="acquire-source", kind="slew", target_id=config["sources"][0]["source_id"],
        resources=["spacecraft"], duration_s=duration_s-2., windows=[TimeWindow(name="turn", start_s=2., end_s=duration_s)],
        parameters={"soap":{"kind":"slew","quaternion_wxyz":target_q}, "target_quaternion_wxyz":target_q,
                    "pointing_at_end":True, "pointing_tolerance_rad":0.0001, "additional_power_w":0.,
                    "produces_observations":False})
    craft.goals.add(command)
    config["system_support_goal_ids"] = [command.name]
    mount = config["system_transmitters"]["radio"]["mount"]
    station = ground.scenario.config["stations"][0]
    view, = virk_geometry_batch([body["quaternion"]], [np.array(body["state_vector"][:3])*1000.],
        station["ecef_m"], scene.epoch_utc, [0.], eop_values(config), mount)
    az, el = min(view["mount_solutions_deg"], key=lambda pair: abs(pair[0]))
    mount["axis_drive"] = {"initial_deg":[az-1.5, el+0.5], "max_speed_deg_s":[0.18,0.12],
        "acceleration_deg_s2":[0.08,0.06], "prepoint_s":duration_s+3.,
        "source":"Учебные пределы двух осей в системе крепления корпуса"}


def make_pair_experiment(*, rounds=1, acquisition_s=62.):
    """Два разных состояния аппаратов, совместная запись и последовательный приём."""
    if type(rounds) is not int or rounds < 1:
        raise ValueError("Нужно положительное число циклов записи и передачи")
    if acquisition_s < 0:
        raise ValueError("Интервал предварительного наведения должен быть неотрицательным")
    cycle_s = 20.0
    horizon = acquisition_s + cycle_s * rounds
    original, system = make_experiment()
    source = original.project.get_item("transmitting-spacecraft").clone()
    ground = original.project.get_item("ground-network").clone()
    for item in (source, ground):
        item.scenario.horizon_s = horizon
    source.scenario.config["resources"]["base_power_w"][-1]["end_s"] = horizon
    source.scenario.config["soap_payload"]["simulation"]["interval"] = horizon
    second = source.clone()
    second.name = "second-spacecraft"
    second.scenario.config["soap_payload"]["spacecraft"]["state_vector"][0] += 1.0
    definition = deepcopy(system.data)
    definition["horizon_s"] = horizon
    definition["observations"][0]["instrument_ids"].append("second-receiver")
    definition["observations"][1]["window_s"] = [16.0, 19.0]
    names = {"body": "second-body", "receiver": "second-receiver", "radio": "second-radio"}
    for item in list(definition["components"]):
        if item["id"] in names:
            definition["components"].append({**deepcopy(item), "id": names[item["id"]]})
    for row in list(definition["model_bindings"]):
        if row["input_ref"] == source.name:
            definition["model_bindings"].append(
                {
                    **row,
                    "component_id": names.get(row["component_id"], row["component_id"]),
                    "input_ref": second.name,
                }
            )
    for row in list(definition["mounts"]):
        if row["carrier_id"] not in names:
            continue
        definition["mounts"].append(
            {
                **deepcopy(row),
                "instrument_id": names[row["instrument_id"]],
                "carrier_id": names[row["carrier_id"]],
            }
        )
    definition["connections"].append(
        {"id": "second-link", "transmitter_id": "second-radio", "receiver_id": "ground-a"}
    )
    # У обоих бортов одна возможность связи после записи и один срок доставки.
    # Только GDS назначает порядок и моменты контактов с общей станцией.
    first_contact = definition["transfers"][0]
    first_contact.update(window_s=[5.0, 14.0], deadline_s=15.0)
    definition["transfers"].append({**deepcopy(first_contact), "id":"deliver-second",
        "connection_id":"second-link", "instrument_ids":["second-receiver"]})
    # Каждый новый контакт доставляет запись именно своего цикла.
    observations = deepcopy(definition["observations"])
    transfers = deepcopy(definition["transfers"])
    for number in range(1, rounds):
        shift = cycle_s * number
        suffix = "-" + str(number + 1)
        for row in observations:
            definition["observations"].append({**deepcopy(row), "id": row["id"] + suffix,
                "window_s": [t + shift for t in row["window_s"]]})
        for row in transfers:
            definition["transfers"].append({**deepcopy(row), "id": row["id"] + suffix,
                "observation_ids": [name + suffix for name in row["observation_ids"]],
                "window_s": [t + shift for t in row["window_s"]], "deadline_s": row["deadline_s"] + shift})
    labels = {"body": "КА-1", "receiver": "Приёмник GP2 · КА-1", "radio": "Передающая антенна · КА-1",
              "second-body": "КА-2", "second-receiver": "Приёмник GP2 · КА-2", "second-radio": "Передающая антенна · КА-2"}
    sky = source.scenario.config["sources"][0]
    labels["target"] = f"Точечный источник GP2 (α {math.degrees(sky['ra_rad']):.2f}°, δ {math.degrees(sky['dec_rad']):+.2f}°, ICRF)"
    for component in definition["components"]:
        component["title"] = labels.get(component["id"], component["title"])
    if acquisition_s:
        for request in definition["observations"] + definition["transfers"]:
            request["window_s"] = [t + acquisition_s for t in request["window_s"]]
            if "deadline_s" in request:
                request["deadline_s"] += acquisition_s
        for number, craft in enumerate((source, second), start=1):
            prepare_pointing(craft, ground, acquisition_s, number)
        # Ground drive slews from its declared park position before the first contact.
        for station in ground.scenario.config["stations"]:
            station["initial_state"]["az_deg"] -= 2.
    definition["planning"].update(max_grid_cells=2000, iterations=40, restarts=2, repair_steps=35)
    pair = system_product("two-spacecraft", definition)
    project = MissionProject(name="shared-receiver")
    for item in (source, second, ground, pair):
        project.add_item(item)
    return (MissionPlanner(project), pair)


INPUT_VERSIONS = {}


def make_project(*, rounds=1, acquisition_s=62.):
    """Три нативных входа и общий мир с окнами контактов обоих аппаратов."""
    planner, _ = make_pair_experiment(rounds=rounds, acquisition_s=acquisition_s)
    with planner:
        return apply_input_versions(planner.project, INPUT_VERSIONS)


PROJECT_CODE = {
    "format_id": "aps-project-code-2.0", "entrypoint": "main.py:main",
    "sections": {
        "project": {"symbol": "main.py:make_project", "projection": "snapshot", "versions": "INPUT_VERSIONS"},
        "program": {"symbol": "main.py:run_experiment", "projection": "regions",
            "planner_parameter": "planner", "project_parameter": "project", "region": "delivery",
            "inputs": {"world": {"entity": "two-spacecraft"}}, "graph_name": "shared-receiver-program"},
    },
}


def run_experiment(planner, project):
    """Общий GDS размещает контакты. Два SOAP и привод станции исполняют один план."""
    world = project.get_item("two-spacecraft")
    # aps:region delivery v2
    # aps:node bind
    bound = planner.run_task(world, task="bind_experiment_system")
    # aps:node program
    intent = planner.run_task(bound, task="compile_experiment_system")
    # aps:node schedule
    schedule = planner.schedule(intent)
    # aps:node check
    checked = planner.check(schedule)
    # aps:node execute
    execution = planner.simulate(checked, seed=42)
    # aps:node delivery
    final_state = planner.inspect(execution, get="final_state")
    # aps:end delivery
    return checked, execution, final_state["transfers"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--run", action="store_true", help="Выполнить общий поиск и связанные физические расчёты"
    )
    parser.add_argument(
        "--two-spacecraft", action="store_true", help="Два аппарата и один наземный получатель"
    )
    parser.add_argument("--rounds", type=int, default=1, help="Число циклов наблюдения и приёма пары КА")
    parser.add_argument("--stages", type=Path, help="Сохранить результаты этапов программы двух КА")
    args = parser.parse_args()
    if args.two_spacecraft and args.run:
        project = make_project(rounds=args.rounds)
        with MissionPlanner(project) as planner:
            plan, execution, transfers = run_experiment(planner, project)
            if plan.status != "FEASIBLE" or not execution.success:
                raise RuntimeError([v.to_dict() for v in plan.violations] or execution.feedback)
            print("Доставка:", transfers)
            if args.stages:
                from planner.runtime.system_science import iter_system_executions
                models = {name: result.telemetry for name, result, _ in iter_system_executions(planner, execution)}
                args.stages.write_text(json.dumps({"plan": plan.to_dict(), "execution": execution.to_dict(),
                                                   "transfers": transfers, "model_telemetry": models}, ensure_ascii=False))
        return
    planner, system = make_pair_experiment(rounds=args.rounds, acquisition_s=62.) if args.two_spacecraft else make_experiment()
    bound = planner.run_task(system, task="bind_experiment_system")
    program = planner.run_task(bound, task="compile_experiment_system")
    print(
        "Цели общей программы:",
        [(goal.name, goal.kind, goal.resources) for goal in program.goals.get_items()],
    )
    if args.run:
        result = planner.evaluate(program, repair_limit=0)
        if not result.feasible:
            raise RuntimeError([v.to_dict() for v in result.schedule.violations])
        print(
            "Расписание:",
            [(action.goal_id, action.start_s, action.duration_s) for action in result.schedule.actions],
        )
        print("Доставка:", result.twin.final_state["transfers"])
        print("Научная генерация:", result.science is not None)


if __name__ == "__main__":
    if (context := preparation_context()) is not None:
        # Подготовка отдельным заданием. В снимок входят переносимые ссылки на научные файлы проекта.
        options = json.loads(context["argv"][1]) if len(context["argv"]) == 2 else {}
        if context.get("input_refs"):
            options["file_refs"] = context["input_refs"]
        project = make_project(**options)
        bindings = {alias: row["entity"] for alias, row in PROJECT_CODE["sections"]["program"]["inputs"].items()}
        write_prepared_inputs(project, context, bindings)
    else:
        main()
