"""S09. Запись двух бортов, доставка на общую станцию, ARIADNA и совместная оценка потока.

Первый скан измеряет опорный источник. Затем оба КА поворачиваются и записывают
исследуемую цель. Все аппаратные параметры ниже являются явными учебными входами.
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


def earth_orientation(epoch, eop_path, file_refs):
    """Интерполировать C04 к эпохе; наземная геометрия и ARIADNA используют один файл."""
    from astropy.time import Time
    from planner.plugins.science.astrometry.ariadna_cfx import eop_window
    mjd = Time(epoch,scale="utc").mjd
    day = math.floor(mjd)
    identity, _, rows = eop_window(eop_path,[day])
    if file_refs is not None and identity["sha256"] != file_refs["eop"]["sha256"]:
        raise ValueError("Для подготовки и корреляции требуется один и тот же C04")
    by_day = {int(row[3]):row for row in rows}
    f = mjd-day
    xp,yp,dut = [(1-f)*float(by_day[day][i])+f*float(by_day[day+1][i]) for i in (4,5,6)]
    return {"xp_rad":math.radians(xp/3600.),"yp_rad":math.radians(yp/3600.),"dut1_s":dut}


def add_ground_observer(project, world, ground, mode, participants):
    """HART15M регистрирует скан у коррелятора. В режиме shared это также антенна приёма обоих КА."""
    from planner.physics.antenna.antenna import az_el
    craft = project.get_item("transmitting-spacecraft")
    sky = deepcopy(craft.scenario.config["sources"])
    sid = "ground-a" if mode=="shared" else "HART15M"
    feed = "feed-ground-a" if mode=="shared" else "hart-feed"
    instrument = {"site_id":sid,"band":"GP2","sample_rate_hz":1000.,"bits_per_sample":2,"streams":1,"representation":"real",
        "capacity_bytes":1000000,"writer_bps":10000.,
        "correlation_channel":{"frequency_hz":40e9,"bandwidth_hz":400.,"polarization":"R","sefd_jy":150.}}
    # XYZ и паспорт CFX из ITRF2014/IVS, как в примере наземной РСДБ S03.
    station = {**deepcopy(ground.scenario.config["stations"][0]),"station_id":sid,"name":"HART15M",
        "ecef_m":[5085490.8006,2668161.4281,-2768692.6691], "max_az_speed_deg_s":2., "max_el_speed_deg_s":1.}
    az,el = az_el(sky[0],station,ground.scenario.epoch_utc,0.,eop_values(ground.scenario.config))
    station["initial_state"]={"az_deg":az-2.,"el_deg":el}
    if mode=="shared":
        observer = ground
        cfg = observer.scenario.config
        cfg["stations"][0]=station
        cfg["sources"].extend(sky)
        cfg["system_instruments"][feed]["observation_contract"]["recorder"]=instrument
        for comp in world["components"]:
            if comp["id"]==sid:
                comp["title"]="HART15M"
    else:
        station.pop("receiver",None)
        observer=ExperimentIntent(name="hart-observatory",goals=Goals(name="ground-goals"),scenario=ground.scenario.clone())
        cfg=observer.scenario.config
        cfg.update(stations=[station],sources=sky)
        cfg.pop("system_instruments",None)
        observer=attach_ground_instrument(observer,instrument_id=feed,title="Приёмник GP2 HART15M",carrier_id=sid,
            position_m=[0.,0.,0.],quaternion_wxyz=[1.,0.,0.,0.],
            observation_contract={"available":True,"unavailable":[],"exclusive_resources":["front-end"],"recorder":instrument})
        world["components"].extend([{"id":sid,"title":"HART15M","kind":"ground_antenna","roles":["carrier"]},
            {"id":feed,"title":"Приёмник GP2 HART15M","kind":"receiver","roles":["instrument"]}])
        world["mounts"].append({"carrier_id":sid,"instrument_id":feed,"position_m":[0.,0.,0.],"quaternion_wxyz":[1.,0.,0.,0.]})
        world["model_bindings"].extend([{"component_id":sid,"input_ref":observer.name,"object_id":"station:"+sid},
            {"component_id":feed,"input_ref":observer.name,"object_id":"instrument:"+feed}])
    observer.scenario.config["minimum_stations_per_science_scan"]=1
    observer.scenario.config["sample_axis_rates"]=True
    for key,source in zip(("target","science-target"),sky,strict=True):
        world["model_bindings"].append({"component_id":key,"input_ref":observer.name,"object_id":"source:"+source["source_id"]})
    for obs in world["observations"]:
        obs["instrument_ids"].append(feed)
    participants["HART15M"] = {"input_ref":observer.name,"station_id":sid,"instrument":feed,"band":"GP2",
                               "log_gain_std":.02,"phase_std_rad":.03,"clock_std_s":1e-13,"orbit_std_m":0.}
    if mode=="separate":
        project.add_item(observer)
    return {"HART15M":{"name":"HART15M","velocity_m_per_year":[-.0011,.0193,.0163],
        "coordinate_epoch_mjd":55197.,"axis_offset_m":1.495,"mount":"AZEL"}}


def make_project(ephemeris_path=None, eop_path=None, *, file_refs=None, rounds=3, ground_mode="none"):
    """Задать физические и измерительные входы двух КА и конечный пункт корреляции."""
    import ariadna_data
    from planner.domain import ObservationGoal, TimeWindow
    from planner.physics.spacecraft.orientation import attitude_for_target
    if type(rounds) is not int or rounds < 2:
        raise ValueError("Нужны скан калибратора и хотя бы один скан научной цели")
    if eop_path is None:
        eop_path = ariadna_data.catalogue_directory()/"EOPC04_14_IAU2000_62-now.cat"
    if file_refs is not None:
        if ephemeris_path is not None:
            raise ValueError("Укажите один комплект входов ARIADNA")
        files = {"file_refs":file_refs}
    else:
        files = {"ephemeris_path":str(Path(ephemeris_path).resolve(strict=True)),
                 "eop_path":str(Path(eop_path).resolve(strict=True))}
    if ground_mode not in ("none","separate","shared"):
        raise ValueError("ground_mode должен быть none, separate или shared")
    planner, pair = make_pair_experiment(rounds=rounds)
    with planner:
        items = [planner.project.get_item(key).clone() for key in ("transmitting-spacecraft","second-spacecraft","ground-network")]
        world = deepcopy(pair.data)

    # В этом опыте для доставки нужна одна станция. Состав и нативная модель
    # описывают один и тот же комплект установленных приборов.
    unused = {"ground-b","ground-c","feed-ground-b","feed-ground-c","ground-star"}
    world["components"]=[r for r in world["components"] if r["id"] not in unused]
    world["model_bindings"]=[r for r in world["model_bindings"] if r["component_id"] not in unused]
    world["mounts"]=[r for r in world["mounts"] if r["instrument_id"] not in unused]
    station_cfg=items[-1].scenario.config
    station_cfg["stations"]=[r for r in station_cfg["stations"] if r["station_id"]=="ground-a"]
    station_cfg["minimum_stations_per_science_scan"]=1
    station_cfg["system_instruments"]={k:v for k,v in station_cfg["system_instruments"].items() if k not in unused}
    # Отдельные наземные сканы в этой постановке не наблюдают VLBI-цель.
    # Станция ground-a обслуживает оба канала доставки.
    world["observations"] = [row for row in world["observations"] if row["target_id"]=="target"]
    world["system_id"] = "space-space-interferometer"
    world["planning"]["max_grid_cells"] = 5000
    # Большое перемещение HART15M между небом и бортом должно поместиться
    # до следующего контакта. GDS по-прежнему выбирает порядок отправителей.
    drive_window = 110. if ground_mode=="shared" else 0.
    switch_s, turn_s = 82.+2*drive_window, 60.
    world["horizon_s"] += turn_s + (2*rounds-1)*drive_window
    if drive_window:
        world["planning"]["max_grid_cells"]=20000
    world["components"].append({"id":"science-target","title":"Исследуемый точечный источник","kind":"sky_source","roles":["target"]})
    next(row for row in world["components"] if row["id"]=="target")["title"] = "Калибратор потока"
    for obs in world["observations"][1:]:
        obs["target_id"] = "science-target"
    for rows,extra in ((world["observations"],0.),(world["transfers"],drive_window)):
        for row in rows:
            cycle = int((row["window_s"][0]-62.)//20.)
            offset = cycle*2*drive_window + extra + (turn_s if cycle>0 else 0.)
            row["window_s"] = [t+offset for t in row["window_s"]]
            if "deadline_s" in row:
                row["deadline_s"] += offset
    eop = earth_orientation(world["epoch_utc"],eop_path,file_refs)
    project = MissionProject(name="space-space")
    participants = {}
    for item in items:
        scene = item.scenario
        scene.horizon_s = world["horizon_s"]
        scene.config["eop"] = deepcopy(eop)
        if item.name != "ground-network":
            cfg = scene.config
            cfg["resources"]["base_power_w"][-1]["end_s"] = scene.horizon_s
            cfg["soap_payload"]["simulation"]["interval"] = scene.horizon_s
            target = deepcopy(cfg["sources"][0])
            target["ra_rad"] += math.radians(.25)
            target["source_id"] = "point-source"
            cfg["sources"].append(target)
            ra,dec = target["ra_rad"],target["dec_rad"]
            q = attitude_for_target([math.cos(dec)*math.cos(ra),math.cos(dec)*math.sin(ra),math.sin(dec)], [1.,0.,0.],[0.,0.,1.],0.)
            turn = ObservationGoal(name="point-at-science", kind="slew", target_id=target["source_id"],
                resources=["spacecraft"], duration_s=turn_s, windows=[TimeWindow(name="turn",start_s=switch_s,end_s=switch_s+turn_s)],
                parameters={"soap":{"kind":"slew","quaternion_wxyz":q},"target_quaternion_wxyz":q,"pointing_at_end":True,
                            "pointing_tolerance_rad":.0001,"additional_power_w":0.,"produces_observations":False})
            item.goals.add(turn)
            cfg["system_support_goal_ids"].append(turn.name)
            if ground_mode=="shared":
                first, *science_scans = world["observations"]
                anchor = item.goals.get("acquire-source").parameters["target_quaternion_wxyz"]
                holds = [(first["window_s"][1],switch_s,anchor,cfg["sources"][0]["source_id"])]
                holds.append((switch_s+turn_s,science_scans[0]["window_s"][0],q,target["source_id"]))
                holds.extend((a["window_s"][1],b["window_s"][0],q,target["source_id"]) for a,b in zip(science_scans,science_scans[1:]))
                for index,(begin,end,pointing,sky_id) in enumerate(holds):
                    if end<=begin:
                        continue
                    hold=ObservationGoal(name=f"hold-field-{index}",kind="attitude_hold",target_id=sky_id,
                        duration_s=end-begin,windows=[TimeWindow(name="hold",start_s=begin,end_s=end)],
                        resources=["spacecraft"],parameters={"soap":{"kind":"stop"},"requires_pointing":True,
                            "target_quaternion_wxyz":pointing,"pointing_tolerance_rad":.0001,
                            "produces_observations":False,"additional_power_w":0.})
                    item.goals.add(hold)
                    cfg["system_support_goal_ids"].append(hold.name)

            world["model_bindings"].append({"component_id":"science-target","input_ref":item.name,"object_id":"source:point-source"})
            # У реального потока 1000 отсчётов/с. Коррелируем 400 Гц в полосе GP2.
            receiver = cfg["system_instruments"]["receiver"]["observation_contract"]["instrument"]
            receiver["recording_streams"][0]["correlation_channel"] = {"frequency_hz":40e9,
                "bandwidth_hz":400., "polarization":"R", "sefd_jy":100. if item.name=="second-spacecraft" else 120.}
            participants[item.name] = {"instrument":"receiver","band":"GP2","log_gain_std":.03,"phase_std_rad":.04,
                                       "clock_std_s":2e-13,"orbit_std_m":.0001}
            if ground_mode=="separate":
                from planner.plugins.experiment.data_transport.routes import configure_delivery_routes
                item=configure_delivery_routes(item,{"ground-a":{"receiver_id":"HART15M","latency_parameter":"latency"}})
            if ground_mode=="shared":
                from planner.physics.spacecraft.orientation import virk_geometry_batch
                mount=cfg["system_transmitters"]["radio"]["mount"]
                body=cfg["soap_payload"]["spacecraft"]
                view,=virk_geometry_batch([body["quaternion"]],[np.array(body["state_vector"][:3])*1000.],
                    [5085490.8006,2668161.4281,-2768692.6691],scene.epoch_utc,[0.],eop_values(cfg),mount)
                az,el=min(view["mount_solutions_deg"],key=lambda pair:abs(pair[0]))
                mount["axis_drive"]["initial_deg"]=[az-1.5,el+.5]
        project.add_item(item)
    positions = add_ground_observer(project,world,project.get_item("ground-network"),ground_mode,participants) if ground_mode!="none" else {}
    world["joint_science"] = {"observation":"array_visibility", "science":"array_point_flux", "config":{
        "data_location":"ground", "processing":{"correlation_latency_s":1.,"fit_latency_s":.5,
            "source":"Учебная постоянная задержка после получения обеих записей и после корреляции"}, "participants":participants, "observation_ids":[row["id"] for row in world["observations"]],
        "point_sources":{"target":{"role":"calibrator","flux_jy":50.},"science-target":{"role":"science","flux_jy":12.}},
        "efficiency":.9,"receiver_id":"HART15M" if ground_mode=="separate" else "ground-a","as_of_s":world["horizon_s"],
        "delay_model":{"engine":"ariadna","stations":positions,"orbit_frame":"GCRS","orbit_max_gap_s":2.,
                       "block_s":.2,"sample_s":.1,"degree":3,"tropo":False,**files}}}
    world["objectives"].append({"name":"precision","metric":"max_flux_std_jy","source":"science","direction":"min","unit":"Jy"})
    world["optimization"] = bandwidth_design(participants)
    project.add_item(system_product("space-space-array",world))
    return apply_input_versions(project,INPUT_VERSIONS)


PROJECT_CODE = {"format_id":"aps-project-code-2.0","entrypoint":"main.py:main","sections":{
    "project":{"symbol":"main.py:make_project","projection":"snapshot","versions":"INPUT_VERSIONS"},
    "program":{"symbol":"main.py:run_experiment","projection":"regions","region":"correlate",
               "planner_parameter":"planner","project_parameter":"project","graph_name":"space-space-flux",
               "inputs":{"world":{"entity":"space-space-array"}}}}}


def run_experiment(planner, project):
    """Назначить общие времена, исполнить оба борта, совместно коррелировать и оценить поток."""
    world = project.get_item("space-space-array")
    # aps:region correlate v2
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
    # aps:node measure
    visibilities = planner.synthesize(execution, seed=42)
    # aps:node estimate
    flux = planner.infer(visibilities)
    # aps:end correlate
    return checked, execution, visibilities, flux


def bandwidth_design(participants):
    """Одна переменная L1 настраивает все потоки на одинаковую полосу корреляции."""
    targets=[]
    for name,spec in participants.items():
        path=["scenario","config","system_instruments",spec["instrument"],"observation_contract"]
        if "station_id" in spec:
            path+=["recorder","correlation_channel","bandwidth_hz"]
        else:
            path+=["instrument","recording_streams",0,"correlation_channel","bandwidth_hz"]
        targets.append({"input_ref":spec.get("input_ref",name),"path":path})
    return {"engine":"nsga","mode":"pareto","repair_limit":0,"parameters":{"generations":1,"population":4},
            "variables":[{"name":"correlation_bandwidth_hz","kind":"parameter","bounds":[200.,400.],"step":200.,"targets":targets}]}


def search_bandwidth(planner,project):
    """Сохранить результаты штатного L1, используя переменные и критерии данного мира."""
    world_name = PROJECT_CODE["sections"]["program"]["inputs"]["world"]["entity"]
    return planner.run_task(project.get_item(world_name), task="optimize_experiment_system")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ephemeris",type=Path,required=True)
    parser.add_argument("--eop",type=Path)
    parser.add_argument("--rounds",type=int,default=3)
    parser.add_argument("--output",type=Path)
    parser.add_argument("--search-dir",type=Path,help="Каталог вариантов L1 и checkpoint поиска")
    parser.add_argument("--ground",choices=("none","separate","shared"),default="none")
    args = parser.parse_args()
    project = make_project(args.ephemeris,args.eop,rounds=args.rounds,ground_mode=args.ground)
    with MissionPlanner(project,run_directory=args.search_dir) as planner:
        plan,execution,measure,estimate = run_experiment(planner,project)
        print(plan.status,execution.success,len(measure.records),estimate.inference,estimate.metrics)
        if args.search_dir:
            front=search_bandwidth(planner,project)
            print("Варианты полосы и целевые показатели:",front.results["front"])
        if args.output:
            args.output.write_text(json.dumps({k:v.to_dict() for k,v in zip(
                ("plan","execution","measurements","estimate"),(plan,execution,measure,estimate))},ensure_ascii=False))


if __name__ == "__main__":
    if (context := preparation_context()) is not None:
        options = json.loads(context["argv"][1]) if len(context["argv"])==2 else {}
        options["file_refs"] = context["input_refs"]
        options["eop_path"] = context["inputs"]["eop"]
        project = make_project(**options)
        write_prepared_inputs(project,context,{"world":PROJECT_CODE["sections"]["program"]["inputs"]["world"]["entity"]})
    else:
        main()
