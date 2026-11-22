"""РСДБ космос–Земля. Программа сканов, исполнение SOAP и видности по ARIADNA.

Фабрика создаёт только входы. Ключ --stages выполняет открытую программу по шагам, --run сохраняет общую оценку. Нужны местные JPL/EOP, SoapAdapter и готовый SOAP runtime.
Приёмники, изображение и доступность станций учебные; координаты и параметры
станций заданы по входам CFX, ITRF2014 и отчёту станции IVS.
"""

from copy import deepcopy
import argparse
from planner.client.project_inputs import apply_input_versions, preparation_context, write_prepared_inputs
import json
from pathlib import Path
from planner.errors import PlannerError
from planner.physics.antenna.antenna import visibility
from planner.physics.astrometry.geometry import eop_values
import math
import erfa
from planner.domain import (
    EngineProfile,
    ExperimentIntent,
    Goals,
    ObservationGoal,
    ScenarioSnapshot,
    TimeWindow,
)
from planner.physics.astrometry.geometry import times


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


def build_interferometry_input(*, seed=42, scan_count=6, service_s=2.0):
    """Короткое расписание с SOAP, тремя станциями и GP3, без генератора данных.

    Источник, stations/SEFD, sky и post-calibration assumptions синтетические.
    Это проверка цепочки, не готовая программа наблюдений Sgr A* или 2–3 суток.
    """
    import math
    from copy import deepcopy
    from planner.domain import TimeWindow
    import erfa
    from planner.domain import EngineProfile, ExperimentIntent
    from planner.physics.astrometry.geometry import apparent_direction
    from planner.physics.astrometry.geometry import earth_matrix

    base = build_spacecraft_input(seed=seed, exposure_s=10.0, scan_count=1)
    scenario = base.scenario
    from planner.plugins.scheduler.spacecraft.goal_references import goal_reference_fields

    scenario.scenario, scenario.name = ("svlbi", "svlbi-demo")
    scenario.goal_reference_fields = goal_reference_fields("svlbi")
    scenario.profile = EngineProfile(name="svlbi", twin="soap")
    source = scenario.config["sources"][0]
    source["source_id"] = "synthetic-image-source"
    calibrator = deepcopy(source)
    calibrator["source_id"] = "synthetic-calibrator"
    # Учебный калибратор смещён на 0,25° по прямому восхождению.
    calibrator["ra_rad"] = (source["ra_rad"] + math.radians(.25)) % (2*math.pi)
    calibrator["provenance"]["ra_offset_deg"] = .25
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
    from planner.physics.spacecraft.orientation import attitude_for_target
    ra, dec = calibrator["ra_rad"], calibrator["dec_rad"]
    calibration = deepcopy(parameters)
    calibration["target_quaternion_wxyz"] = attitude_for_target(
        [math.cos(dec)*math.cos(ra), math.cos(dec)*math.sin(ra), math.sin(dec)], [1.,0.,0.], [0.,0.,1.], 0.)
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
        calibration_parameters=calibration,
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
    from planner.domain import Goals, ObservationGoal, TimeWindow
    from planner.errors import PlannerError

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
        "receiver_bands": {
            name: {"rf_range_ghz": list(limits), "max_bandwidth_hz": 4e9}
            for name, limits in [
                ("GP2", (33.0, 50.0)),
                ("GP3", (84.0, 116.0)),
                ("GP4", (211.0, 275.0)),
                ("GP5", (300.0, 373.0)),
            ]
        },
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


def build_antenna_input(*, seed=42, scan_count=8):
    """Явные физические входы этого опыта и окна сканов."""
    epoch = "2026-10-09T00:00:00Z"
    instant = times(epoch, 0.0, 0.0)
    meridian = float(erfa.era00(instant.ut1.jd1, instant.ut1.jd2))
    stations = []
    for index, (longitude, latitude) in enumerate(((-20, 40), (0, 55), (30, 45))):
        stations.append(
            {
                "station_id": f"synthetic-{index}",
                "name": f"Учебная станция {index + 1}",
                "available": True,
                "ecef_m": erfa.gd2gc(1, math.radians(longitude), math.radians(latitude), 100.0).tolist(),
                "initial_state": {"az_deg": 180.0, "el_deg": 45.0},
                "az_limits_deg": [-180.0, 540.0],
                "el_limits_deg": [5.0, 90.0],
                "min_elevation_deg": 10.0,
                "max_az_speed_deg_s": 10.0,
                "max_el_speed_deg_s": 10.0,
                "az_acceleration_deg_s2": 5.0,
                "el_acceleration_deg_s2": 5.0,
                "settle_s": 2.0,
                "provenance": {"kind": "synthetic", "flight_validated": False},
            }
        )
    sources = [
        {
            "source_id": f"source-{i}",
            "ra_rad": (meridian + offset) % (2 * math.pi),
            "dec_rad": math.radians(declination),
            "frame": "ICRF",
            "enabled": True,
            "provenance": {"kind": "synthetic"},
        }
        for i, (offset, declination) in enumerate(((-0.65, 10), (0.6, 15), (-0.25, 70), (0.4, -5)))
    ]
    horizon = float(scan_count * 120 + 60)
    config = {
        "description": "Учебная геометрия и ограничения движения; не каталог физических станций",
        "sources": sources,
        "stations": stations,
        "eop": {"xp_rad": 0.0, "yp_rad": 0.0, "dut1_s": 0.0},
        "minimum_stations_per_science_scan": 3,
        "scan_duration_range_s": [20.0, 30.0],
        "geometry_step_s": 5.0,
        "constraints": [],
        "target_observations_per_day": 1400,
        "observation_unit": "network_scan",
        "data_latency": {"status": "not_modeled"},
        "gds": {"iterations": 300, "restarts": 2, "repair_steps": 80, "seed": seed},
        "planning_metrics": {"action_kinds": ["science_scan"]},
        "objectives": [
            {
                "name": "scheduled_time",
                "source": "planning",
                "metric": "scheduled_time_s",
                "direction": "max",
                "unit": "s",
            },
            {
                "name": "station_time",
                "source": "planning",
                "metric": "resource_time_s",
                "direction": "min",
                "unit": "s",
            },
            {
                "name": "targets",
                "source": "planning",
                "metric": "target_count",
                "direction": "max",
                "unit": "1",
            },
        ],
    }
    scenario = ScenarioSnapshot(
        frame="ICRF",
        name="antenna-demo",
        scenario="antennaarray",
        epoch_utc=epoch,
        horizon_s=horizon,
        time_quantum_s=5.0,
        seed=seed,
        config=config,
        profile=EngineProfile(twin="antenna", name="scheduling"),
        sandbox=True,
    )
    goals = Goals(name="goals")
    for index in range(scan_count):
        goals.add(
            ObservationGoal(
                name=f"scan-{index}",
                target_id=sources[index % len(sources)]["source_id"],
                kind="science_scan",
                duration_s=25.0,
                resources=[s["station_id"] for s in stations],
                windows=[TimeWindow(name="window", start_s=60.0 + index * 120, end_s=100.0 + index * 120)],
            )
        )
    return ExperimentIntent(name="antenna-demo", scenario=scenario, goals=goals, seed=seed)


def ground_inputs(ephemeris_path=None, eop_path=None, *, seed=42, file_refs=None):
    """Наземные координаты и параметры CFX заданы здесь, без другого примера.

    XYZ — m, скорость — m/year, смещение оси — m, эпоха координат — MJD.
    BADARY и KALYAZIN заданы по CFX внешней ARIADNA; HART15M — по ITRF2014
    и материалам IVS. Ссылки по каждому входу приведены в главе S01.
    """
    if file_refs is not None:
        if ephemeris_path is not None or eop_path is not None:
            raise ValueError("Выберите пути файлов или закреплённые входы проекта")
        files = {"file_refs": deepcopy(file_refs)}
    else:
        ephemeris = Path(ephemeris_path).expanduser().resolve(strict=True)
        if not ephemeris.is_file():
            raise ValueError("ephemeris_path должен указывать на файл JPL")
        if eop_path is None:
            import ariadna_data
            eop_path = ariadna_data.catalogue_directory() / "EOPC04_14_IAU2000_62-now.cat"
        files = {"ephemeris_path": str(ephemeris), "eop_path": str(Path(eop_path).expanduser().resolve(strict=True))}
    ground = build_antenna_input(seed=seed, scan_count=1).scenario
    station_data = [
        (
            "BADARY",
            [-838200.9324, 3865751.5664, 4987670.908],
            [-0.02696, -0.00142, -0.0035],
            -0.004,
            54466.0,
            "AZEL",
        ),
        ("KALYAZIN", [2731190.445, 2126198.279, 5339535.645], [0.0, 0.0, 0.0], 0.0, 51544.5, "AZEL"),
        (
            "HART15M",
            [5085490.8006, 2668161.4281, -2768692.6691],  # ITRF2014, эпоха 2010.0.
            [-0.0011, 0.0193, 0.0163],
            1.495,  # Межосевое смещение, м (геодезическая съёмка).
            55197.0,
            "AZEL",
        ),
    ]
    parameters = {}
    for station, (name, xyz, velocity, axis, epoch, mount) in zip(
        ground.config["stations"], station_data, strict=True
    ):
        station["ecef_m"] = xyz
        station["station_id"] = name
        if name == "HART15M":
            # IVS 2014, HartRAO, табл. 1. Ускорения, начальное положение, settle — входы опыта.
            station.update(max_az_speed_deg_s=2.,max_el_speed_deg_s=1.,
                           az_acceleration_deg_s2=.6,el_acceleration_deg_s2=.4,settle_s=2.)
        parameters[station["station_id"]] = {
            "name": name,
            "velocity_m_per_year": velocity,
            "coordinate_epoch_mjd": epoch,
            "axis_offset_m": axis,
            "mount": mount,
        }
    return (
        ground,
        {"engine": "ariadna", **files, "stations": parameters},
    )


def science_settings(source_id):
    """Вернуть малую статическую модель: один Jy в центре, GP3, два узла каждой квадратуры."""
    return {
        "bands": {
            "GP3": {
                "frequency_hz": 100000000000.0,
                "bandwidth_hz": 1000000000.0,
                "coherence_time_s": 5.0,
                "correlator_efficiency": 0.9,
            }
        },
        "spacecraft_sefd_jy": {"GP3": 1000.0},
        "calibration_covariance_jy2": None,
        "time_quadrature_order": 2,
        "frequency_quadrature_order": 2,
        "sky_model": {
            "source_id": source_id,
            "image_jy_per_pixel": [[0.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 0.0]],
            "pixel_direction_cosine": 1e-08,
            "max_dense_pixels": 9,
            "reference_frequency_hz": 100000000000.0,
            "spectral_index": 0.0,
        },
        "reconstruction": {"ridge_precision_jy_minus2": 0.0, "tolerance": 1e-10, "max_iterations": 200},
        "dense_budget": {
            "max_visibilities": 64,
            "max_operator_elements": 4096,
            "max_covariance_elements": 16384,
        },
        "geometry": {
            "source_id": source_id,
            "sample_interval_s": 5.0,
            "max_samples": 64,
            "beam_weighting": "equal_samples",
            "beam_grid": {"shape": [3, 3], "pixel_direction_cosine": 1e-08, "max_pixels": 9},
        },
    }


def make_intent(ephemeris_path=None, eop_path=None, *, seed=42, scan_count=4, gap_s=35, station_count=1, file_refs=None):
    """Вернуть совместную программу сканов и поворотов с запасом орбиты для ARIADNA.

    ephemeris_path — местный файл JPL; eop_path — местный C04 рядом с каталогами.
    Если EOP не передан, используется комплект ariadna_data. Выбирается первая
    из явно заданных станций, видящая учебную цель на всём интервале скана.
    """
    if type(gap_s) is not int or gap_s < 0 or type(station_count) is not int or station_count < 1:
        raise ValueError("Задайте целый неотрицательный промежуток и положительное число станций")
    ground, delay = ground_inputs(ephemeris_path, eop_path, seed=seed, file_refs=file_refs)
    intent = build_interferometry_input(seed=seed, scan_count=scan_count)
    scene, config = intent.scenario, intent.scenario.config
    # Пауза перед каждой следующей парой «обслуживание + скан».
    # По обоим краям остаются узлы орбиты для интерполяции внешней ARIADNA.
    # Первый наземный slew начинается из парковки. Перед сменой направления
    # оставляем окно для поворота аппарата, длительность проверяет SOAP в GDS.
    config["transition"]["idle_hold_parameters"] = {"additional_power_w":0.}
    offset = 140.
    previous = None
    slews = []
    for goal in intent.goals.get_items():
        if goal.kind == "service_scan":
            if previous is not None:
                offset += gap_s
                if previous != goal.target_id:
                    duration = 60.
                    offset += duration
                    stop = goal.windows[0].start_s + offset
                    target = goal.parameters["target_quaternion_wxyz"]
                    slews.append(ObservationGoal(name="turn-for-"+goal.name,kind="slew",target_id=goal.target_id,
                        resources=["spacecraft"],duration_s=duration,
                        windows=[TimeWindow(name="slew-window",start_s=stop-duration,end_s=stop)],
                        parameters={"soap":{"kind":"slew","quaternion_wxyz":target},
                                    "target_quaternion_wxyz":target,"pointing_at_end":True,"transition_to":goal.name,
                                    "pointing_tolerance_rad":goal.parameters["pointing_tolerance_rad"],
                                    "produces_observations":False,"additional_power_w":0.}))
            previous = goal.target_id
        for window in goal.windows:
            window.set({"start_s": window.start_s + offset, "end_s": window.end_s + offset})
    for slew in slews:
        intent.goals.add(slew)
    scene.horizon_s += offset + 20.
    config["soap_payload"]["simulation"]["interval"] = scene.horizon_s
    config["soap_timeout_s"] = 15.0
    config["transition"]["max_native_evaluations"] = 40
    config["resources"] = resource_inputs(scene.horizon_s)
    science_scan = next((goal for goal in intent.goals.get_items() if goal.kind == "science_scan"))
    begin, end = (science_scan.windows[0].start_s, science_scan.windows[0].end_s)
    source = config["sources"][0]
    candidates = []
    for template, station in zip(config["stations"], ground.config["stations"], strict=True):
        candidate = deepcopy(template)
        candidate.update(deepcopy(station))
        candidate.update(drive_mount="AZEL",
            station_id=station["station_id"], ecef_m=station["ecef_m"], availability=[[0.0, scene.horizon_s]]
        )
        candidate["provenance"] = {
            "synthetic": True,
            "coordinates": ("ITRF2014 at 2010.0, table 2.3" if station["station_id"]=="HART15M" else "upstream ARIADNA CFX example"),
            "drive_rates": ("IVS HartRAO 2014, table 1" if station["station_id"]=="HART15M" else "synthetic"),
            "acceleration_and_settle": "synthetic",
            "sefd": "explicit synthetic sensitivity",
            "availability": "declared tutorial interval",
        }
        if visibility(
            source,
            candidate,
            scene.epoch_utc,
            begin,
            end,
            eop_values(config),
            step_s=1.0,
            retain_samples=False,
        )["visible"]:
            candidates.append(candidate)
    if not candidates:
        raise PlannerError("DEMO_GEOMETRY_UNAVAILABLE", "Ни одна заданная станция не видит учебный скан")
    config["stations"] = candidates[:station_count]
    config["ground_drive"] = {"engine":"antenna", "profile":"continuous-tracking-v3"}
    for goal in intent.goals.get_items():
        if goal.kind in ("science_scan","calibration_scan"):
            goal.parameters["ground_station_ids"] = [station["station_id"] for station in config["stations"]]
            goal.resources.extend("station:"+sid for sid in goal.parameters["ground_station_ids"])
    config["svlbi_receivers"] = {"space-GP3": {"carrier": "spacecraft", "band": "GP3"}}
    for station in config["stations"]:
        sid = station["station_id"]
        station["name"] = delay["stations"][sid]["name"]
        config["svlbi_receivers"][sid+"-GP3"] = {"carrier":"station:"+sid, "band":"GP3"}
    config["array_id"] = "tutorial-space-ground-baseline"
    delay["stations"] = {s["station_id"]: delay["stations"][s["station_id"]] for s in config["stations"]}
    delay.update(orbit_frame="GCRS", orbit_max_gap_s=1.0, block_s=6.0, sample_s=1.0, degree=3)
    config["science"] = science_settings(source["source_id"]) | {"delay_model": delay}
    scene.profile.observation, scene.profile.science = ("visibility", "image")
    intent.provenance.update(
        purpose="full_soap_ariadna_visibility_api_example",
        production_configuration=False,
        scientific_acceptance=False,
        calibration="linked offset calibration after each triplet; synthetic post-calibration covariance",
    )
    return intent


def make_world(intent):
    """Состав той же постановки для доски. Имена привязок указывают на её реальные объекты."""
    from planner.plugins.experiment.composition import compose_experiment

    scene = intent.scenario
    config = scene.config
    components = [{"id": "spacecraft", "title": "Орбитальный телескоп", "kind": "spacecraft", "roles": ["carrier"]}]
    bindings = [{"component_id":"spacecraft", "input_ref":intent.name, "object_id":"spacecraft"}]
    mounts = []
    for station in config["stations"]:
        sid = station["station_id"]
        components.append({"id":"station:"+sid, "title":station["name"], "kind":"ground_antenna", "roles":["carrier"]})
        bindings.append({"component_id":"station:"+sid, "input_ref":intent.name, "object_id":"station:"+sid})
    for name, receiver in config["svlbi_receivers"].items():
        carrier = receiver["carrier"]
        location = "борт" if carrier=="spacecraft" else next(c["title"] for c in components if c["id"]==carrier)
        components.append({"id":name, "title":"Приёмник "+receiver["band"]+" · "+location, "kind":"receiver", "roles":["instrument"]})
        bindings.append({"component_id":name, "input_ref":intent.name, "object_id":"instrument:"+name})
        mounts.append({"instrument_id":name,"carrier_id":carrier,"position_m":[0.,0.,0.],"quaternion_wxyz":[1.,0.,0.,0.]})
    for source in config["sources"]:
        sid = source["source_id"]
        components.append({"id": sid, "title": sid, "kind": "sky_source", "roles": ["target"]})
        bindings.append({"component_id": sid, "input_ref": intent.name, "object_id": "source:" + sid})
    observations = [{"id": g.name, "target_id": g.target_id, "instrument_ids": list(config["svlbi_receivers"]),
                     "window_s": [g.windows[0].start_s, g.windows[0].end_s], "duration_s": g.duration_s}
                    for g in intent.goals.get_items() if g.kind in {"science_scan", "calibration_scan"}]
    return compose_experiment("space-ground-array", system_id="Интерферометр космос–Земля",
        epoch_utc=scene.epoch_utc, horizon_s=scene.horizon_s, components=components, model_bindings=bindings,
        mounts=mounts, observations=observations)


def search_bandwidth(planner, intent):
    """L1 варьирует обрабатываемую полосу GP3 при фиксированных источнике и скорости записи."""
    search = intent.clone()
    search.scenario.config["objectives"] = [
        {"name": "image_error", "source": "science", "metric": "image_nrmse", "direction": "min", "unit": "1"}
    ]
    return planner.optimize(search, variables=[{"name": "correlator_bandwidth", "kind": "config",
        "path": ["science", "bands", "GP3", "bandwidth_hz"], "bounds": [500000000., 1000000000.]}],
        generations=1, population=4)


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
    "sections": {
        "project": {"symbol":"main.py:make_project", "projection":"snapshot", "versions":"INPUT_VERSIONS"},
        "world": {"symbol": "main.py:make_world", "projection": "snapshot"},
        "program": {"symbol": "main.py:run_experiment", "projection": "regions", "region": "interferometry",
                    "planner_parameter": "planner", "project_parameter": "project", "graph_name": "svlbi-image",
                    "inputs": {"world": {"entity": "space-ground-array"}}}
    },
}


def run_experiment(planner, project):
    """План GDS, проверка, фактическая орбита SOAP, видности и восстановление яркости."""
    world = project.get_item("space-ground-array")
    # aps:region interferometry v2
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
    image = planner.infer(visibilities)
    # aps:end interferometry
    return checked, execution, visibilities, image


REPORT_SCHEMA = {
    "type": "object",
    "required": ["feasible", "executed_scans", "science_metrics", "metric_units"],
    "properties": {
        "feasible": {"type": "boolean"},
        "executed_scans": {"type": ["integer", "null"], "minimum": 0},
        "science_metrics": {"type": ["object", "null"]},
        "metric_units": {"type": "object"},
    },
    "additionalProperties": False,
}


def make_report(planner, evaluation, *, name="my-interferometry-report"):
    """Схема передачи принадлежит этому опыту; измените её под свой анализ.

    Здесь выбраны число исполненных сканов и метрики научной модели.
    Батарея, накопители, два радиоканала и особый science_score не обязательны.
    Неизвестная наука остаётся None, единицы берутся из ответа L4.
    """
    from planner.domain import DataProduct

    report = DataProduct(
        name=name,
        format_id="my-interferometry-report-1.0",
        data_schema=REPORT_SCHEMA,
        data={
            "feasible": evaluation.feasible,
            "executed_scans": (
                sum(a.kind == "science_scan" for a in evaluation.twin.executed_actions)
                if evaluation.twin
                else None
            ),
            "science_metrics": deepcopy(evaluation.science.metrics) if evaluation.science else None,
            "metric_units": deepcopy(evaluation.science.metric_units) if evaluation.science else {},
        },
        provenance={"evaluation_ref": evaluation.name, "evaluation_fingerprint": evaluation.fingerprint()},
    )
    return planner.configure(planner.project, entity=report.to_dict())


def main():
    """Сохранить явные входы; --run выполняет GDS, SOAP и ARIADNA."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ephemeris", type=Path, required=True)
    parser.add_argument("--eop", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--run", action="store_true", help="Выполнить планирование, SOAP и полную ARIADNA")
    parser.add_argument("--search", action="store_true", help="Провести поиск L1 с вычислением физики и изображения для вариантов")
    parser.add_argument("--stages", action="store_true", help="Выполнить и сохранить отдельные шаги графа")
    parser.add_argument("--scans", type=int, default=4, help="Число научных сканов, после каждой тройки — калибровка")
    parser.add_argument("--gap-s", type=int, default=35, help="Промежуток между группами обслуживания и скана, с")
    parser.add_argument("--stations", type=int, default=1, help="Максимум видимых наземных станций")
    args = parser.parse_args()
    intent = make_intent(args.ephemeris, args.eop, scan_count=args.scans, gap_s=args.gap_s, station_count=args.stations)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(intent.to_dict(), ensure_ascii=False, indent=2) + "\n")
    if args.run or args.stages or args.search:
        from planner import MissionPlanner
        project = make_project(intent=intent)
        world = project.get_item(PROJECT_CODE["sections"]["program"]["inputs"]["world"]["entity"])
        directory = args.output.with_suffix(".run") if args.search else None
        with MissionPlanner(project, run_directory=directory) as planner:
            if args.stages:
                values = run_experiment(planner, project)
                result = {name: value.to_dict() for name, value in zip(
                    ("plan", "execution", "measurements", "estimate"), values, strict=True)}
                args.output.with_suffix(".stages.json").write_text(json.dumps(result, ensure_ascii=False))
            if args.run:
                bound = planner.run_task(world, task="bind_experiment_system")
                program = planner.run_task(bound, task="compile_experiment_system")
                result = planner.evaluate(program)
                args.output.with_suffix(".result.json").write_text(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
                assert result.feasible and result.science is not None
                report = make_report(planner, result)
                args.output.with_suffix(".report.json").write_text(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
            if args.search:
                bound = planner.run_task(world, task="bind_experiment_system")
                program = planner.run_task(bound, task="compile_experiment_system")
                front = search_bandwidth(planner, program)
                args.output.with_suffix(".search.json").write_text(json.dumps(front.to_dict(), ensure_ascii=False))
    print(args.output)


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
