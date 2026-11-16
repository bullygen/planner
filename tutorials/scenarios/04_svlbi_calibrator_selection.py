"""КРСДБ: каталог → настоящее перенаведение → сканы и зависимости калибровки.

Все источники, измерения каталога и SEFD синтетические. Измеренная длительность
разворота получена SOAP; точность переноса фаз/амплитуд этот пример не измеряет.
По умолчанию наука выключена. --intent позволяет передать свою задачу;
для видностей нужны явные visibility/image и полная внешняя ARIADNA.
"""

from mission_planner.domain.simulation import native_result_view
import argparse
import json
from pathlib import Path
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import ExperimentIntent, MissionProject
from mission_planner.domain.plans import require_checked
from mission_planner.operations.workflow import configured_science
from mission_planner.plugins.scheduler.spacecraft.observation_sequence import execution_dependencies
from mission_planner.storage.local_project_store import ProjectStore, digest
from mission_planner.storage.payloads import externalize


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


def build_calibration_input(*, seed=42):
    """КРСДБ: синтетические измерения, два отдельных калибратора и отвергнутый третий.

    Короткая интеграционная задача; не каталог ALMA и не параметры реальных AGN.
    Окна науки фиксированы, обслуживание/калибровку размещает GDS с native slew.
    """
    import math
    from copy import deepcopy
    from mission_planner.domain import TimeWindow
    from mission_planner.plugins.science.data_products import calibration_catalogue

    intent = build_interferometry_input(seed=seed, scan_count=3)
    scenario, horizon = (intent.scenario, 180.0)
    scenario.horizon_s = horizon
    for station in scenario.config["stations"]:
        station["availability"] = [[0.0, horizon]]
    scenario.config["soap_payload"]["simulation"]["interval"] = horizon
    scenario.config["resources"] = resource_inputs(horizon)
    scenario.config["orientation"]["reference_axis_body"] = [0.0, 0.0, 1.0]
    source = scenario.config["sources"][0]
    scenario.config["sources"] = [source]
    sources, contracts = ([], {})
    for sid, offset, variability in (
        ("synthetic-near", 0.001, 0.01),
        ("synthetic-far", 0.003, 0.02),
        ("synthetic-variable", 0.0001, 0.5),
    ):
        calibrator = dict(
            deepcopy(source),
            source_id=sid,
            ra_rad=(source["ra_rad"] + offset) % (2 * math.pi),
            roles=["phase"],
            priority=1.0,
            measurements={
                "GP3": {
                    "epoch_utc": scenario.epoch_utc,
                    "evidence_ref": "synthetic integration fixture; no measured sky source",
                    "flux_jy": 2.0,
                    "compact_fraction": 0.95,
                    "fractional_variability": variability,
                }
            },
        )
        sources.append(calibrator)
    calibration = next((g for g in intent.goals.get_items() if g.kind == "calibration_scan"))
    calibration.windows = [TimeWindow(name="free-calibration", start_s=38.0, end_s=horizon - 2.0)]
    service = intent.goals.get(calibration.parameters["service_goal_id"])
    service.windows = [TimeWindow(name="free-service", start_s=36.0, end_s=horizon - 12.0)]
    request = {
        "role": "phase",
        "bands": ["GP3"],
        "max_separation_deg": 1.0,
        "minimum_flux_jy": {"GP3": 1.0},
        "minimum_compactness": 0.8,
        "max_fractional_variability": 0.1,
        "max_measurement_age_days": 30.0,
        "required_station_ids": [s["station_id"] for s in scenario.config["stations"]],
    }
    calibration.parameters["calibration_request"] = request
    for candidate in sources:
        contracts[candidate["source_id"]] = {
            "duration_s": 10.0,
            "windows_s": [[38.0, horizon - 2.0]],
            "roll_rad": 0.0,
            "pointing_tolerance_rad": 0.0001,
            "additional_power_w": 20.0,
            "bands": ["GP3"],
            "recording_streams": deepcopy(calibration.parameters["recording_streams"]),
            "provenance": {"synthetic": True},
        }
    scenario.config["svlbi_calibration"] = {
        "catalogue": calibration_catalogue(name="synthetic-svlbi-calibrators", sources=sources).to_dict(),
        "contracts": contracts,
        "selection_order": ["slew_s"],
        "max_combinations": 4,
    }
    # Собственная программа: калибруем только первые два наблюдения.
    # Третье независимо от этой калибровки; подготовку калибратора здесь
    # не запрашиваем. Нужный разворот всё равно рассчитывается SOAP.
    from mission_planner.domain import Goals

    observations = [g for g in intent.goals.get_items() if g.kind == "science_scan"]
    calibration.parameters["calibrates_goal_ids"] = [g.name for g in observations[:2]]
    for goal in observations[2:]:
        goal.parameters.pop("calibration_goal_id", None)
    calibration.parameters.pop("service_goal_id")
    selected_goals = Goals(name="my-observation-program")
    for goal in intent.goals.get_items():
        if goal.name != service.name:
            selected_goals.add(goal)
    intent.goals = selected_goals
    scenario.config["constraints"] = [rule for rule in scenario.config["constraints"]
        if service.name not in (rule["expression"]["before"], rule["expression"]["after"])]
    intent.name = "svlbi-catalogue-demo"
    return intent


def observation_sequence(
    science_source_id,
    calibrator_id,
    *,
    scan_count,
    scan_duration_s,
    service_s,
    calibration_duration_s,
    window_start_s,
    window_end_s,
    bands,
    routine_parameters,
    calibration_parameters,
    service_parameters,
    batch_id="svlbi-batch",
):
    """L1→L2: явные service/scan/triplet calibration, без оценки времени slew.

    routine_parameters и calibration_parameters задают разные наведения и
    запись. service_parameters задаёт собственную мощность обслуживания;
    только его наведение/stop наследуются от следующего скана. Сервис не
    записывает научные данные. После него скан начинается без дополнительной
    паузы; произвольная пауза и native slew допускаются перед обслуживанием.
    """
    import math
    from copy import deepcopy
    from mission_planner.domain import Goals, ObservationGoal, TimeWindow
    from mission_planner.errors import PlannerError

    if (
        type(scan_count) is not int
        or scan_count < 1
        or (not batch_id)
        or (not bands)
        or any(
            (
                type(v) not in (float, int) or not math.isfinite(v)
                for v in (scan_duration_s, service_s, calibration_duration_s, window_start_s, window_end_s)
            )
        )
        or (not 10 <= scan_duration_s <= 300)
        or (service_s < 1)
        or (calibration_duration_s <= 0)
        or (not 0 <= window_start_s < window_end_s)
    ):
        raise PlannerError("SCAN_BATCH_INVALID", "Нарушены scan/service/calibration интервалы")
    if (
        set(service_parameters) != {"additional_power_w"}
        or type(service_parameters["additional_power_w"]) not in (float, int)
        or (not math.isfinite(service_parameters["additional_power_w"]))
        or (service_parameters["additional_power_w"] < 0)
    ):
        raise PlannerError(
            "SCAN_BATCH_INVALID",
            "Укажите дополнительную мощность service; запись и полосы ему не назначаются",
        )
    goals, constraints, previous = (Goals(name=batch_id), [], None)
    anchor = f"{batch_id}:science-0"

    def append(name, target, kind, duration, parameters, *, adjacent=False):
        """Порядок задаётся hard precedence; начальные даты остаются решениями GDS."""
        nonlocal previous
        goals.add(
            ObservationGoal(
                name=name,
                target_id=target,
                kind=kind,
                duration_s=duration,
                resources=["spacecraft"],
                windows=[TimeWindow(name="science-window", start_s=window_start_s, end_s=window_end_s)],
                parameters=deepcopy(parameters),
            )
        )
        if previous:
            constraints.append(
                {
                    "name": f"before-{name}",
                    "kind": "hard",
                    "approval_state": "draft",
                    "owner": "scenario",
                    "evidence_refs": ["vision_svlbi:scan-calibration"],
                    "expression": {
                        "kind": "precedence",
                        "before": previous,
                        "after": name,
                        "min_gap_s": 0.0,
                        **({"max_gap_s": 0.0} if adjacent else {}),
                    },
                }
            )
        previous = name

    def scan(name, target, kind, duration, parameters):
        service = "service-for-" + name
        params = deepcopy(parameters)
        params.update(
            bands=list(bands),
            produces_observations=True,
            batch_id=batch_id,
            batch_anchor_goal_id=anchor,
            service_goal_id=service,
        )
        support = dict(
            service_parameters,
            soap={"kind": "stop"},
            requires_pointing=True,
            produces_observations=False,
            services_goal_id=name,
            batch_anchor_goal_id=anchor,
            target_quaternion_wxyz=deepcopy(params["target_quaternion_wxyz"]),
            pointing_tolerance_rad=params["pointing_tolerance_rad"],
        )
        append(service, target, "service_scan", service_s, support)
        append(name, target, kind, duration, params, adjacent=True)

    for index in range(scan_count):
        parameters = dict(routine_parameters, scan_index=index)
        if index // 3 < scan_count // 3:
            parameters["calibration_goal_id"] = f"{batch_id}:calibration-{index // 3}"
        scan(f"{batch_id}:science-{index}", science_source_id, "science_scan", scan_duration_s, parameters)
        if (index + 1) % 3 == 0:
            scan(
                f"{batch_id}:calibration-{index // 3}",
                calibrator_id,
                "calibration_scan",
                calibration_duration_s,
                dict(
                    calibration_parameters,
                    calibrates_goal_ids=[f"{batch_id}:science-{i}" for i in range(index - 2, index + 1)],
                ),
            )
    return (goals, constraints)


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


def build_interferometry_input(*, seed=42, scan_count=6, service_s=2.0):
    """Короткое расписание с SOAP, тремя станциями и GP3, без генератора данных.

    Источник, stations/SEFD, sky и post-calibration assumptions синтетические.
    Это проверка цепочки, не готовая программа наблюдений Sgr A* или 2–3 суток.
    """
    import math
    from copy import deepcopy
    from mission_planner.domain import TimeWindow
    import erfa
    from mission_planner.domain import EngineProfile, ExperimentIntent
    from mission_planner.physics.astrometry.geometry import apparent_direction
    from mission_planner.physics.astrometry.geometry import earth_matrix

    base = build_spacecraft_input(seed=seed, exposure_s=10.0, scan_count=1)
    scenario = base.scenario
    from mission_planner.plugins.scheduler.spacecraft.goal_references import goal_reference_fields

    scenario.scenario, scenario.name = ("svlbi", "svlbi-demo")
    scenario.goal_reference_fields = goal_reference_fields("svlbi")
    scenario.profile = EngineProfile(name="svlbi", twin="soap")
    source = scenario.config["sources"][0]
    source["source_id"] = "synthetic-image-source"
    calibrator = deepcopy(source)
    calibrator["source_id"] = "synthetic-calibrator"
    calibrator["provenance"]["co_located_test_calibrator"] = True
    scenario.config["sources"].append(calibrator)
    parameters = deepcopy(base.goals.get_items()[0].parameters)
    parameters["recording_streams"] = [
        {
            "sample_rate_hz": 4000000000.0,
            "bits_per_sample": 2,
            "streams": 2,
            "representation": "real",
            "group_fractions": [0.0, 0.5, 0.5, 0.0, 0.0, 0.0, 0.0],
        }
    ]
    horizon = float((scan_count + scan_count // 3) * (10.0 + service_s) + 4)
    goals, constraints = observation_sequence(
        source["source_id"],
        calibrator["source_id"],
        scan_count=scan_count,
        scan_duration_s=10.0,
        service_s=service_s,
        calibration_duration_s=10.0,
        window_start_s=0.0,
        window_end_s=horizon - 2.0,
        bands=["GP3"],
        routine_parameters=parameters,
        calibration_parameters=parameters,
        service_parameters={"additional_power_w": 20.0},
    )
    start = 0.0
    for goal in goals.get_items():
        goal.windows = [TimeWindow(name="reference", start_s=start, end_s=start + goal.duration_s)]
        start += goal.duration_s
    scenario.horizon_s = horizon
    scenario.config["soap_payload"]["simulation"]["interval"] = horizon
    scenario.config["constraints"] = constraints
    scenario.config["resources"] = resource_inputs(horizon)
    scenario.config["geometry_step_s"] = 5.0
    direction = earth_matrix(scenario.epoch_utc, 0.0, 0.0, 0.0, 0.0) @ apparent_direction(
        source["ra_rad"], source["dec_rad"], scenario.epoch_utc, 0.0, 0.0
    )
    lon, lat = (math.atan2(direction[1], direction[0]), math.asin(direction[2]))
    scenario.config["array_id"] = "synthetic-three-stations"
    scenario.config["stations"] = [
        {
            "station_id": f"synthetic-{i}",
            "ecef_m": erfa.gd2gc(1, lon + dl, lat + dp, 100.0).tolist(),
            "bands": ["GP3"],
            "availability": [[0.0, horizon]],
            "available": True,
            "min_elevation_deg": 10.0,
            "sefd_jy": {"GP3": 2000.0 + i * 100.0},
            "provenance": {"synthetic": True},
        }
        for i, (dl, dp) in enumerate(((-0.2, -0.1), (0.1, 0.1), (0.2, -0.1)))
    ]
    scenario.config.pop("science", None)
    scenario.config["planning_metrics"] = {"action_kinds": ["science_scan"]}
    scenario.config["objectives"] = [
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
    ]
    return ExperimentIntent(name="svlbi-demo", scenario=scenario, goals=goals, seed=seed)


def build_spacecraft_input(*, seed=42, exposure_s=1200.0, scan_count=2):
    """Рабочий SOAP sandbox; exposure<1200 — только короткая интеграционная проверка.

    Цели этого короткого опыта используют одно выбранное направление.
    Параметры аппарата, источника и длительности заданы ниже явно.
    """
    import math
    import numpy as np
    from mission_planner.plugins.scheduler.spacecraft.goal_references import goal_reference_fields
    from mission_planner.domain import Goals, ObservationGoal, TimeWindow
    from mission_planner.errors import PlannerError
    from astropy.coordinates import get_body_barycentric
    from scipy.optimize import minimize
    from mission_planner.domain import EngineProfile, ExperimentIntent, ScenarioSnapshot
    from mission_planner.physics.astrometry.geometry import times
    from mission_planner.physics.spacecraft.orientation import attitude_for_target
    from mission_planner.physics.spacecraft.orientation import normalized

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


def main(output, *, intent=None):
    """Сохранить выбор, исполнение и переносимый проект; L4 подключается явно.

    Неудачный поиск также оставляет receipt. Входной intent не изменяется.
    Возвращается словарь результатов после успешного исполнения.
    """
    output = Path(output)
    intent = build_calibration_input() if intent is None else intent.clone()
    if not intent.scenario.config.get("svlbi_calibration"):
        raise ValueError("Пример требует каталог и контракты калибраторов")
    project = MissionProject(name="svlbi-calibrator-selection")
    project.add_item(intent)
    planner = MissionPlanner(project)
    observer, _ = configured_science(planner.registry, intent.scenario)
    if observer is not None and intent.scenario.profile.observation != "visibility":
        raise ValueError("Научная ветвь примера требует observation=visibility")
    schedule = planner.schedule(intent)
    receipt = {
        "status": schedule.status,
        "violations": [v.to_dict() for v in schedule.violations],
        "selection": schedule.diagnostics.get("svlbi_calibration_selection"),
        "intent_hash": digest(intent.to_dict()),
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(receipt, ensure_ascii=False, indent=2))
    require_checked(schedule)
    selected = next((a for a in schedule.actions if a.kind == "calibration_scan"))
    trials = receipt["selection"]["attempts"]
    feasible = [row for row in trials if row["status"] == "FEASIBLE"]
    best = min(feasible, key=lambda row: row["slew_s"])
    assert best["selected"][selected.goal_id] == selected.target_id
    execution = planner.simulate(schedule)
    receipt.update(
        native_success=execution.success,
        soap_result=native_result_view(execution.provenance["soap_result"]),
        execution_violations=[v.to_dict() for v in execution.feedback.violations],
    )
    output.write_text(json.dumps(receipt, ensure_ascii=False, indent=2))
    assert execution.success, [v.to_dict() for v in execution.feedback.violations]
    altered = execution.clone()
    altered.executed_actions = [a for a in altered.executed_actions if a.goal_id != selected.goal_id]
    altered.success = False
    affected = set(selected.parameters["calibrates_goal_ids"])
    usable, dependency_errors = execution_dependencies(schedule, altered.executed_actions)
    assert not affected.intersection((a.goal_id for a in usable))
    dataset, science, partial_count = (None, None, None)
    if observer is not None:
        dataset = planner.synthesize(execution)
        science = planner.infer(dataset)
        partial = observer.generate(altered)
        affected_names = {a.name for a in schedule.actions if a.goal_id in affected}
        assert not affected_names.intersection((row["scan_id"] for row in partial.records))
        partial_count = len(partial.records)
    receipt.update(
        native_success=execution.success,
        soap_result=native_result_view(execution.provenance["soap_result"]),
        schedule_hash=schedule.checked_hash,
        actions=[a.to_dict() for a in schedule.actions],
        selected_evidence=schedule.diagnostics["svlbi_calibration_evidence"],
        science_enabled=observer is not None,
        nominal_visibilities=len(dataset.records) if dataset is not None else None,
        missing_calibration_visibilities=partial_count,
        science_metrics=science.metrics if science is not None else None,
        usable_science_after_mask=sum((a.kind == "science_scan" for a in usable)),
        dependency_violations=[v.to_dict() for v in dependency_errors],
        msb_journal_entries=len(planner.journal.entries),
        applicability=[
            "genuine GDS/SOAP; search scope is recorded in selection attempts",
            "station availability and visibility checked for each explicitly linked observation",
            "physical inputs are taken from the supplied intent; defaults are synthetic",
            "post-execution calibration mask removal, not hardware fault dynamics",
            "not multiday or flight/scientific acceptance",
        ],
    )
    store = ProjectStore(output.with_suffix(".store"))
    project_id = "svlbi-calibrators"
    if not store.project_path(project_id).exists():
        store.create(project_id, "Выбор калибратора КРСДБ")
    bundle_project = MissionProject(name=project_id)
    bundle_project.create_item()
    bundle_project.get_item("metadata").title = "Выбор калибратора КРСДБ"
    for item in (intent, schedule, execution, dataset, science):
        if item is not None:
            bundle_project.add_item(externalize(item, store, project_id))
    store.save(project_id, bundle_project)
    bundle = output.with_suffix(".tar.gz")
    store.export_bundle(project_id, bundle)
    receipt["portable_bundle"] = str(bundle)
    output.write_text(json.dumps(receipt, ensure_ascii=False, indent=2))
    print(
        json.dumps(
            {
                k: receipt[k]
                for k in ("status", "native_success", "selection", "nominal_visibilities", "science_metrics")
            },
            ensure_ascii=False,
        )
    )
    return receipt


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output", type=Path, default=Path("build/certification/svlbi-calibrator-selection.json")
    )
    parser.add_argument("--intent", type=Path, help="Явный вход, включая научный профиль при необходимости")
    args = parser.parse_args()
    main(
        args.output,
        intent=ExperimentIntent.from_dict(json.loads(args.intent.read_text())) if args.intent else None,
    )
