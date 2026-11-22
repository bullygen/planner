"""Общий опыт двух КА: SoapAdapter → орбиты → полная ARIADNA космос–космос.

Без --run создаются только входы. --run требует локальный JPL и EOP; никакой
замены задержек нет. Это короткий инженерный контроль, без модели шума,
калибровки, видностей, доставки записей или оценки научной точности.
"""

import argparse
from copy import deepcopy
from dataclasses import asdict
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from planner.client.project_inputs import apply_input_versions, preparation_context, write_prepared_inputs
from planner.plugins.experiment.experiment_system import system_product
from planner.plugins.science.astrometry.ariadna_array import AriadnaArrayProgram
from planner import MissionPlanner
from planner.domain import Goals, MissionProject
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


def make_experiment():
    """Две отдельные орбиты, один источник и общее двухсекундное наблюдение."""
    planner, original = make_observing_system()
    second = planner.project.get_item("spacecraft-conditions").clone()
    second.name = "second-spacecraft"
    second.scenario.config["soap_payload"]["spacecraft"]["state_vector"][0] += 1.0
    planner.project.add_item(second)
    value = deepcopy(original.data)
    for component in original.data["components"]:
        if "target" not in component["roles"]:
            value["components"].append({**deepcopy(component), "id": "second-" + component["id"]})
    for binding in original.data["model_bindings"]:
        value["model_bindings"].append(
            {
                **binding,
                "input_ref": second.name,
                "component_id": binding["component_id"]
                if binding["component_id"] == "target"
                else "second-" + binding["component_id"],
            }
        )
    value["mounts"].append(
        {**deepcopy(value["mounts"][0]), "instrument_id": "second-receiver", "carrier_id": "second-body"}
    )
    value["observations"][0]["instrument_ids"].append("second-receiver")
    value["objectives"] = [
        {
            "name": "observing_time",
            "source": "planning",
            "metric": "scheduled_time_s",
            "direction": "max",
            "unit": "s",
        }
    ]
    system = system_product("space-space-program", value)
    planner.project.add_item(system)
    return (planner, system)


INPUT_VERSIONS = {}


def make_project():
    """Создать обе физические модели и состав, включая версии входов из конструктора."""
    planner, _ = make_experiment()
    with planner:
        return apply_input_versions(planner.project, INPUT_VERSIONS)


PROJECT_CODE = {"format_id": "aps-project-code-2.0", "entrypoint": "main.py:main", "sections": {
    "project": {"symbol": "main.py:make_project", "projection": "snapshot", "versions": "INPUT_VERSIONS"},
    "program": {"symbol": "main.py:run_experiment", "projection": "regions", "region": "dynamics",
                "planner_parameter": "planner", "project_parameter": "project", "graph_name": "two-orbit-execution",
                "inputs": {"world": {"entity": "space-space-program"}}},
}}


def run_experiment(planner, project, world):
    """Привязать выбранный состав, построить план GDS и опубликовать общее исполнение L3."""
    # aps:region dynamics v2
    # aps:node bind
    bound = planner.run_task(world, task="bind_experiment_system")
    # aps:node program
    program = planner.run_task(bound, task="compile_experiment_system")
    # aps:node schedule
    schedule = planner.schedule(program)
    # aps:node check
    candidate = planner.check(schedule)
    # aps:node execute
    execution = planner.simulate(candidate)
    # aps:end dynamics
    return project.get_item(execution.name)


def delay_polynomials(planner, execution, *, ephemeris_path=None, eop_path=None, file_refs=None):
    """Прочитать сохранённые траектории двух бортов и получить станционные полиномы ARIADNA."""
    if not execution.success:
        raise RuntimeError([row.to_dict() for row in execution.feedback.violations])
    configuration = {
        "engine": "ariadna",
        "stations": {},
        "orbit_frame": "GCRS",
        "orbit_max_gap_s": 5.0,
        **({"file_refs": file_refs} if file_refs is not None else
           {"ephemeris_path": str(ephemeris_path), "eop_path": str(eop_path)}),
        "block_s": 0.2,
        "sample_s": 0.1,
        "degree": 3,
        "tropo": False,
    }
    array = AriadnaArrayProgram.from_system(
        planner,
        execution,
        input_refs=["spacecraft-conditions", "second-spacecraft"],
        observation_ids=["record-signal"],
        configuration=configuration,
    )
    polynomials = array.calculate()
    scan = next(a for a in execution.executed_actions if a.goal_id == "record-signal")
    baseline = array.baseline(polynomials, scan.target_id, "spacecraft-conditions", "second-spacecraft",
                              scan.start_s + scan.duration_s / 2)
    return (execution, polynomials, baseline)


def calculate_delays(planner, system, *, ephemeris_path, eop_path):
    execution = run_experiment(planner, planner.project, system)
    return delay_polynomials(planner, execution, ephemeris_path=ephemeris_path, eop_path=eop_path)


def delays_from_bundle(bundle, execution_name, *, ephemeris_path=None, eop_path=None, context=None):
    """Повторить только расчёт задержек по переносимой копии проекта с результатом L3."""
    from planner.domain import ArtifactRef, TwinRunResult
    from planner.plugins.science.astrometry.ariadna_inputs import CATALOGUES
    from planner.storage.local_project_store import ProjectStore

    with TemporaryDirectory(dir=context["run_directory"] if context else None) as temporary:
        store = ProjectStore(Path(temporary))
        project = store.import_bundle("delay-analysis", bundle)
        execution = project.get_item(execution_name)
        if not isinstance(execution, TwinRunResult):
            raise ValueError(f"В проекте нет выбранного исполнения L3: {execution_name}")
        refs = None
        if context:
            refs = {}
            for key in ("ephemeris", "eop", *CATALOGUES):
                reference = ArtifactRef.from_dict(context["input_refs"][key])
                store.put_artifact_file(project.name, context["inputs"][key], role=reference.role,
                                        media_type=reference.media_type, expected_reference=reference)
                refs[key] = reference.to_dict()
        with MissionPlanner(project, artifact_store=store) as planner:
            return delay_polynomials(planner, execution, ephemeris_path=ephemeris_path, eop_path=eop_path, file_refs=refs)


def run_nominal(planner, system):
    """Общий GDS и два настоящих L3, затем обозначенный номинальный интерфейс L4."""
    from planner.plugins.science_channels import read_channel_result

    run = planner.pipeline(
        {
            "execution": {"operation": "run_task", "obj": system, "task": "evaluate_experiment_system"},
            "analysis": {
                "operation": "run_task",
                "obj": "@execution",
                "task": "analyze_execution_channels",
                "channels": [
                    {
                        "channel_id": "nominal-ariadna",
                        "observation": "ariadna_nominal",
                        "science": "workflow_science",
                    }
                ],
            },
        }
    )
    report = read_channel_result(planner.materialize(run.output))
    assert report["source_execution_success"] and report["workflow_status"] == "COMPLETE"
    assert report["channels"][0]["workflow_placeholder"]
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--nominal", action="store_true", help="Пройти L4 без вычисления научных задержек")
    parser.add_argument("--ephemeris", type=Path)
    parser.add_argument("--eop", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--project-bundle", type=Path, help="Переносимый проект с сохранёнными исполнениями L3")
    parser.add_argument("--execution", help="Имя сохранённого общего исполнения для расчёта задержек")
    args = parser.parse_args()
    context = None
    if args.execution and os.environ.get("APS_SCRIPT_CONTEXT"):
        context = json.loads(Path(os.environ["APS_SCRIPT_CONTEXT"]).read_text())
        args.project_bundle = Path(context["inputs"]["project_bundle"])
        args.output = Path(context["outputs"]["polynomials"])
    if bool(args.execution) != bool(args.project_bundle):
        parser.error("Для сохранённого исполнения укажите и проект, и имя результата")
    if args.nominal and (args.ephemeris or args.eop or args.execution):
        parser.error("--nominal не использует научные файлы или сохранённое исполнение")
    if args.run and not args.nominal and not context and (args.ephemeris is None or args.eop is None):
        parser.error("--run требует --ephemeris и --eop")
    if args.execution:
        if not args.run:
            parser.error("Для расчёта по сохранённому исполнению добавьте --run")
        execution, polynomials, baseline = delays_from_bundle(args.project_bundle, args.execution,
            ephemeris_path=args.ephemeris, eop_path=args.eop, context=context)
    else:
        project = make_project()
        system = project.get_item(PROJECT_CODE["sections"]["program"]["inputs"]["world"]["entity"])
        if not args.run:
            print("Подготовлен общий состав:", system.name)
            return
        with MissionPlanner(project) as planner:
            if args.nominal:
                report = run_nominal(planner, system)
                print(json.dumps(report, ensure_ascii=False))
                if args.output:
                    args.output.parent.mkdir(parents=True, exist_ok=True)
                    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
                return
            execution, polynomials, baseline = calculate_delays(planner, system, ephemeris_path=args.ephemeris, eop_path=args.eop)
    print("Два L3 подтвердили общее наблюдение:", execution.success)
    print("Разность станционных результатов ARIADNA, s:", baseline)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(asdict(polynomials), ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    if (context := preparation_context()) is not None:
        world = PROJECT_CODE["sections"]["program"]["inputs"]["world"]["entity"]
        write_prepared_inputs(make_project(), context, {"world": world})
    else:
        main()
