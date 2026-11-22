"""S02. Спектральная линия, общий опорный скан и две разгрузки космического телескопа.

Открытая программа соединяет GDS, SOAP и радиометр. Пример использует
учебные коэффициенты и испытательную конфигурацию системы разгрузки.
"""
import argparse
from planner.domain.collection_overrides import apply_record_overrides
from planner.client.project_inputs import apply_input_versions, preparation_context, write_prepared_inputs
import json
from pathlib import Path
from planner.plugins.parameters import ParameterRecord, ParameterRegistry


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


def make_configuration(target_id, *, band="GP3", reference_target=None, spectrum=False):
    """Вернуть science.radiometer для указанной пары ID источника и диапазона.

    Поток постоянен: 5 Jy; SEFD 1000 Jy, полоса 1 MHz, одна поляризация.
    Все числа имеют синтетическое происхождение. Функция не запускает SOAP.
    """
    definitions = [
        ("sefd", "flux_density", "Jy", receiver_setup()[1]),
        ("bandwidth", "frequency", "Hz", 1000000.0),
        ("polarizations", "count", "1", 1),
        ("efficiency", "dimensionless", "1", 1.0),
        ("flux", "flux_density", "Jy", 5.0),
    ]
    sources = [{"target_id": target_id, "band": band, "flux_parameter": "flux"}]
    if reference_target is not None:
        definitions.append(("reference_flux", "flux_density", "Jy", 2.0))
        sources.append({"target_id": reference_target, "band": band, "flux_parameter": "reference_flux"})
    slopes = {target_id: "source_slope"}
    if spectrum:
        definitions.extend([
            ("amplitude", "flux_density", "Jy", 40.),
            ("center", "frequency", "Hz", 100e9 + 62500.),
            ("sigma", "frequency", "Hz", 75000.),
            ("source_slope", "flux_density", "Jy", 2.),
        ])
        if reference_target is not None:
            slopes[reference_target] = "reference_slope"
            definitions.append(("reference_slope", "flux_density", "Jy", -1.))
    records = [
        ParameterRecord(
            parameter_id=key,
            label=key,
            quantity=quantity,
            unit=unit,
            value=value,
            parameter_bounds=None,
            source_kind="synthetic",
            calibration_status="not_calibrated",
            coverage=["tutorial-radiometer"],
            model_assumptions=["Учебная постоянная характеристика, не измерение аппаратуры"],
            source_url_or_ref="declared-radiometer-example",
            retrieval_date="2026-11-22",
        )
        for key, quantity, unit, value in definitions
    ]
    registry = ParameterRegistry("tutorial-radiometer", "tutorial-radiometer", 1, records)
    configuration = {
        "schema_version": "single-dish-radiometry-1.0",
        "parameter_registry": registry.to_dict(),
        "receivers": {band: {key: key for key in ("sefd", "bandwidth", "polarizations", "efficiency")}},
        "sources": sources,
        "data_location": "acquired",
        "noise": {"type": "independent", "source_ref": "declared-independent-thermal-noise"},
        "rank_rtol": 1e-12,
        "measurement_assumptions": "unpolarized_unresolved_constant_flux; known_subtracted_baseline; fixed_system_noise_at_operating_point",
    }
    if spectrum:
        # Полоса 1 MHz разбита на 32 канала. У крайних каналов нет обоих соседей.
        response = []
        for center in range(1, 31):
            weights = [0.] * 32
            weights[center-1:center+2] = [.25, .5, .25]
            response.append(weights)
        configuration["measurement_assumptions"] = "unresolved_gaussian_line; linear_continuum; rectangular_channels; independent_thermal_noise"
        configuration["line_spectrum"] = {
            "band": band, "target_id": target_id, "frequency_frame": "receiver",
            "edges_hz": [100e9 - 500000 + i * 31250 for i in range(33)], "response": response,
            "amplitude_parameter": "amplitude", "center_parameter": "center", "sigma_parameter": "sigma",
            "slope_parameters": slopes,
            "fit": {"initial_center_hz": 100e9, "initial_sigma_hz": 120000.,
                    "sigma_bounds_hz": [20000., 350000.], "flux_scale_jy": 10.},
        }
    return configuration


def set_reference_pointing(scene, off):
    """Вариант программы с отдельным наведением для общего опорного измерения."""
    import math
    from planner.domain import TimeWindow
    from planner.physics.spacecraft.orientation import attitude_for_target

    scene.horizon_s = 88.
    config = scene.config
    config["soap_payload"]["simulation"]["interval"] = scene.horizon_s
    config["resources"]["base_power_w"][0]["end_s"] = scene.horizon_s
    source = config["sources"][0]
    # Оба источника имеют заданные синтетические потоки. Разные направления
    # требуют проверки фактического манёвра SOAP между экспозициями.
    ra, dec = source["ra_rad"] + math.radians(.25), source["dec_rad"]
    reference = {**source, "source_id": "reference-direction", "ra_rad": ra}
    config["sources"].append(reference)
    off.target_id = reference["source_id"]
    off.windows = [TimeWindow(name="reference-window", start_s=77., end_s=81.)]
    direction = [math.cos(dec)*math.cos(ra), math.cos(dec)*math.sin(ra), math.sin(dec)]
    off.parameters["target_quaternion_wxyz"] = attitude_for_target(direction, [1., 0., 0.], [0., 0., 1.], 0.)
    return off.target_id


def receiver_setup():
    """Паспорт установленного приёмника. SEFD задаёт уровень теплового шума в Ян."""
    # aps:parameter receiver-title
    title = "Спектральный радиометр GP3"
    # aps:parameter receiver-sefd
    sefd_jy = 1000.0
    return title, sefd_jy


def version_names():
    """Новые входы сохраняются под отдельными именами при изменении прибора и программы."""
    # aps:parameter spacecraft-version
    physical = "spacecraft-demo"
    # aps:parameter world-version
    world = "radiometer-world"
    return physical, world


def make_intent(*, seed=42, on_off=True, spectrum=True, wheel_dumps=True):
    """Задать экспозиции по 4 s и запись 0,5 MB/s. Вариант ON/OFF содержит два ON и общий OFF.

    seed сохраняется в задаче. Динамика исполняется внешней SOAP только при
    последующем вызове планирования или моделирования, а не этой фабрикой.
    """
    intent = build_spacecraft_input(seed=seed, exposure_s=4.0, scan_count=3 if on_off else 1)
    scene = intent.scenario
    scene.profile.observation, scene.profile.science = ("radiometer_observation", "radiometer_gls")
    goals = list(intent.goals.get_items())
    for goal in goals:
        goal.parameters["bands"] = ["GP3"]
        goal.parameters["recording_streams"] = [
            {
                "band": "GP3",
                "representation": "real",
                "sample_rate_hz": 2000000.0,
                "bits_per_sample": 2,
                "streams": 1,
                "group_fractions": [1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
            }
        ]
    reference = set_reference_pointing(scene, goals[-1]) if on_off else None
    instrument = make_configuration(goals[0].target_id, reference_target=reference, spectrum=spectrum)
    if on_off:
        instrument["on_off_pairs"] = [{"on_goal": goal.name, "off_goal": goals[-1].name, "band": "GP3"}
                                       for goal in goals[:-1]]
    scene.config["science"] = {"radiometer": instrument}
    scene.config["soap_timeout_s"] = 15.0
    scene.config["transition"]["max_native_evaluations"] = 12
    intent.provenance.update(
        purpose="radiometer_api_example",
        production_configuration=False,
        instrument_inputs=("receiver-frame line and linear continua, synthetic thermal noise" if spectrum else
                           "explicit synthetic constant flux, sensitivity, bandwidth and independence"),
    )
    # Источник определяет направление. Смонтированный прибор задаёт единую
    # схему записи и допуск наведения для всех экспозиций программы мира.
    from planner.plugins.experiment.spacecraft.system_program import attach_observing_instrument
    for target in scene.config["sources"]:
        target.update(mode="point", priority=1., scientific_value=1., urgency=0.)
    intent = attach_observing_instrument(intent, instrument_id="radiometer", title=receiver_setup()[0],
        position_m=[0.,0.,0.], quaternion_wxyz=[1.,0.,0.,0.],
        observation_contract={"roll_rad":0., "pointing_tolerance_rad":goals[0].parameters["pointing_tolerance_rad"],
            "partial_science_allowed":False, "instrument":{"name":"GP3", "provenance":{"source":"tutorial"},
            "exclusive_resources":["radiometer"], "additional_power_w":goals[0].parameters.get("additional_power_w",0.),
            "bands":["GP3"], "recording_streams":goals[0].parameters["recording_streams"]}})
    if wheel_dumps:
        add_wheel_unloads(intent)
        intent.scenario.config["system_support_goal_ids"] = [
            g.name for g in intent.goals.get_items() if g.kind != "point"]
    intent.name = version_names()[0]
    return intent


def add_wheel_unloads(intent):
    """Две разгрузки с измерением изменения импульса и обязательной стабилизацией."""
    from planner.domain import TimeWindow
    from planner.plugins.scheduler.spacecraft.propulsion_actions import dump_and_stabilize

    scene = intent.scenario
    config = scene.config
    payload = config["soap_payload"]
    # После первой разгрузки давление света и гравитационный момент
    # продолжают менять момент маховиков между наблюдениями.
    # Начальное состояние из soap_configuration — покой. Измеряем накопление
    # при разгоне, торможении и удержании под внешними моментами в самом опыте.
    engines = []
    for axis in range(3):
        for lever in (-1., 1.):
            for sign in (-1., 1.):
                position, velocity = [0.]*3, [0.]*3
                position[(axis+2) % 3] = lever
                velocity[(axis+1) % 3] = 2000.*sign
                engines.append({"position": position, "effective_exhaust_velocity_body_m_s": velocity,
                                "propellant_mass_kg": 2., "max_thrust_n": 2.})
    payload["control_systems"]["pulse_engines"] = {"count": len(engines), "parameters": engines}
    config["resources"].update(initial_propellant_kg=24., propellant_reserve_kg=1.)
    # Снять общий OFF первым, затем один раз навестись на источник.
    # Две научные экспозиции разделены разгрузкой и восстановлением наведения.
    from planner.domain import ObservationGoal
    points = list(intent.goals.get_items())
    science_pointing = points[0].parameters["target_quaternion_wxyz"]
    ons = [goal for goal in points if goal.target_id == points[0].target_id]
    refs = [goal for goal in points if goal.target_id != points[0].target_id]
    if refs:
        reference, = refs
        payload["spacecraft"]["quaternion"] = reference.parameters["target_quaternion_wxyz"]
        reference.windows = [TimeWindow(name="reference-window", start_s=2., end_s=2.+reference.duration_s)]
        start, duration = reference.windows[0].end_s, 60.
        slew = ObservationGoal(name="point-at-source", kind="slew", target_id=ons[0].target_id,
            duration_s=duration, resources=["spacecraft"],
            windows=[TimeWindow(name="slew", start_s=start, end_s=start+duration)],
            parameters={"soap":{"kind":"slew", "quaternion_wxyz":science_pointing},
                        "target_quaternion_wxyz":science_pointing, "pointing_at_end":True,
                        "pointing_tolerance_rad":ons[0].parameters["pointing_tolerance_rad"],
                        "produces_observations":False, "additional_power_w":0.})
        intent.goals.add(slew)
    for index, goal in enumerate(ons):
        start = 76. + 244.*index
        goal.windows = [TimeWindow(name="science-window",start_s=start,end_s=start+goal.duration_s)]
    config["transition"]["max_native_evaluations"] = 36
    second = max(350., ons[-1].windows[0].end_s+20.)
    scene.horizon_s = second + 124.
    payload["simulation"].update(interval=scene.horizon_s, step=.25, output_step=1.)
    config["resources"]["base_power_w"][0]["end_s"] = scene.horizon_s
    for index, start in enumerate((90., second), 1):
        stop = start + 120.
        support, constraints = dump_and_stabilize(name=f"unload-{index}",
            window=TimeWindow(name="operation",start_s=start,end_s=stop), dump_duration_s=20.,
            stabilization_duration_s=100., policy={"offset_s":70., "slope_s_per_mm_s":14.},
            delta_v_measure="total", target_quaternion_wxyz=science_pointing,
            pointing_tolerance_rad=ons[0].parameters["pointing_tolerance_rad"], wheel_residual_limits_nms=[1e-6]*4,
            angular_rate_limit_rad_s=1e-7, dump_power_w=0., stabilization_power_w=0.)
        for goal in support.get_items():
            first = start if goal.kind == "momentum_dump" else start + 20.
            goal.windows = [TimeWindow(name="reserved",start_s=first,end_s=first+goal.duration_s)]
            intent.goals.add(goal)
        config["constraints"].extend(constraints)


def make_observations(intent):
    """Сканам ON и OFF принадлежат окна исходных целей. Разгрузки остаются в программе носителя."""
    return [{"id":g.name,"target_id":g.target_id,"instrument_ids":["radiometer"],
                     "window_s":[g.windows[0].start_s,g.windows[0].end_s],"duration_s":g.duration_s}
                    for g in intent.goals.get_items() if g.kind=="point"]


def observation_edits():
    """Правки строк привязаны к ID скана и содержимому исходной версии."""
    # aps:parameter scan-edits
    edits = []
    return edits


def make_world(intent):
    """Носитель, радиометр и два направления той же наблюдательной программы."""
    from planner.plugins.experiment.composition import compose_experiment
    scene = intent.scenario
    receiver = scene.config.get("system_instruments", {}).get("radiometer", {})
    mount = receiver.get("mount", {})
    components = [{"id":"spacecraft","kind":"spacecraft","roles":["carrier"],"title":"Космический телескоп"},
                  {"id":"radiometer","kind":"receiver","roles":["instrument"],"title":receiver.get("title", receiver_setup()[0])}]
    bindings = [{"component_id":"spacecraft","input_ref":intent.name,"object_id":"spacecraft"},
                {"component_id":"radiometer","input_ref":intent.name,"object_id":"instrument:radiometer"}]
    for source in scene.config["sources"]:
        sid = source["source_id"]
        components.append({"id":sid,"kind":"sky_source","roles":["target"],"title":sid})
        bindings.append({"component_id":sid,"input_ref":intent.name,"object_id":"source:"+sid})
    observations = apply_record_overrides(make_observations(intent), observation_edits())
    return compose_experiment(version_names()[1],system_id="Одиночный телескоп",epoch_utc=scene.epoch_utc,
        horizon_s=scene.horizon_s,components=components,model_bindings=bindings,observations=observations,
        mounts=[{"instrument_id":"radiometer","carrier_id":"spacecraft","position_m":mount.get("position_m", [0.,0.,0.]),
                 "quaternion_wxyz":mount.get("quaternion_wxyz", [1.,0.,0.,0.])}])


# Новые версии мира и физических входов из конструктора; исходные модели строятся ниже по своим параметрам.
INPUT_VERSIONS = {}


def make_project(*, intent=None, **options):
    from planner.domain import MissionProject
    if intent is None:
        intent = make_intent(**options)
    project = MissionProject(name="experiment")
    project.add_item(intent)
    project.add_item(make_world(intent))
    return apply_input_versions(project, INPUT_VERSIONS)


PROJECT_CODE = {
    "format_id": "aps-project-code-2.0", "entrypoint": "main.py:main",
    "parameters": {
        "spacecraft-version": {"symbol":"main.py:version_names", "title":"Версия модели аппарата",
                               "targets":[{"binding":"physical", "path":["name"]}]},
        "world-version": {"symbol":"main.py:version_names", "title":"Версия программы наблюдений",
                          "targets":[{"binding":"world", "path":["name"]}]},
        "receiver-title": {"symbol":"main.py:receiver_setup", "title":"Название радиометра",
                           "targets":[{"binding":"physical","path":["scenario","config","system_instruments","radiometer","title"]},
                                      {"binding":"world","path":["data","components",1,"title"]}]},
        "receiver-sefd": {"symbol":"main.py:receiver_setup", "title":"Эквивалентная плотность потока системы", "unit":"Jy",
                          "targets":[{"binding":"physical","path":["scenario","config","science","radiometer","parameter_registry","parameters",0,"value"]}]},
        "scan-edits": {"symbol":"main.py:observation_edits", "title":"Правки экспозиций",
                       "overrides":{"binding":"world", "path":["data","observations"], "id_field":"id"}}
    },
    "generators": {"radiometer": {"entrypoint":"main.py", "files":["main.py"],
                                  "parameters":["spacecraft-version","world-version","receiver-title","receiver-sefd","scan-edits"]}},
    "sections": {
        "goals": {"symbol":"main.py:make_observations", "projection":"collection",
                  "target":{"entity":"radiometer-world","path":"/data/observations","id_field":"id"}},
        "project": {"symbol":"main.py:make_project", "projection":"snapshot", "versions":"INPUT_VERSIONS"},
        "world": {"symbol": "main.py:make_world", "projection": "snapshot"},
        "program": {"symbol": "main.py:run_experiment", "projection": "regions", "region": "radiometry",
                    "planner_parameter": "planner", "project_parameter": "project", "graph_name": "spectral-line",
                    "inputs": {"world": {"entity": "radiometer-world","prepared":{"generator":"radiometer","binding":"world"}}}}
    },
}


def run_experiment(planner, project):
    """Связать отсчёт потока с выполненной экспозицией и оценкой его ошибки."""
    world = project.get_item("radiometer-world")
    # aps:region radiometry v2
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
    measurements = planner.synthesize(execution, seed=42)
    # aps:node estimate
    estimate = planner.infer(measurements)
    # aps:end radiometry
    return checked, execution, measurements, estimate


def main():
    """Сохранить постановку и, по выбору, результаты её пяти операций."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--stages", action="store_true", help="Выполнить L2–L4 и записать результаты рядом с входом")
    parser.add_argument("--short", action="store_true", help="Только научные экспозиции и наведение на OFF")
    args = parser.parse_args()
    intent = make_intent(wheel_dumps=not args.short)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(intent.to_dict(), ensure_ascii=False, indent=2) + "\n")
    if args.stages:
        from planner import MissionPlanner
        project = make_project(intent=intent)
        with MissionPlanner(project) as planner:
            values = run_experiment(planner, project)
            result = {key: value.to_dict() for key, value in
                      zip(("plan", "execution", "measurements", "estimate"), values, strict=True)}
        args.output.with_suffix(".stages.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(args.output)


if __name__ == "__main__":
    if (context := preparation_context()) is not None:
        # Подготовка отдельным заданием. В снимок входят переносимые ссылки на научные файлы проекта.
        options = json.loads(context["argv"][1]) if len(context["argv"]) == 2 else {}
        if context.get("input_refs"):
            options["file_refs"] = context["input_refs"]
        project = make_project(**options)
        physical, world = version_names()
        base_scans = make_observations(project.get_item(physical))
        write_prepared_inputs(project, context, {"physical":physical, "world":world},
                              collections={"scan-edits":base_scans})
    else:
        main()
