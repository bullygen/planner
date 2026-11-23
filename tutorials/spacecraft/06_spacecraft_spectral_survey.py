"""Spacecraft: три направления, сравнение native slew и перенос блока.

python tutorials/spacecraft/06_spacecraft_spectral_survey.py --output build/certification/survey-native.json
Нужен закреплённый SOAP. Координаты, экспозиции и аппаратура явно учебные.
Число точек, экспозиции и окно задаются ниже; это короткий инженерный опыт.
L4 подтверждает экспозиции, не спектральную чувствительность реального прибора.
"""

from planner.domain.simulation import native_result_view
import argparse
import json
import time
from pathlib import Path
from planner.plugins.twin.spacecraft.soap_adapter import SoapSimulator
from soap_adapter.cache import CachedSoapSimulator
from planner.domain import MissionProject
from planner.domain.plans import insert_block, move_block, require_checked
from planner.plugins.scheduler.checker import check_schedule
from planner.plugins.science.spacecraft.spacecraft import SingleDishObservationEngine
from planner.plugins.science.spacecraft.spacecraft import SingleDishScienceEngine
from planner.plugins.twin.spacecraft.soap_twin import SoapTwin
from planner.plugins.scheduler.spacecraft.spacecraft_mission import plan_spectral_survey
from planner.plugins.scheduler.spacecraft.spacecraft_mission import spectral_survey_block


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


def build_survey_input():
    """Три направления с экспозициями 10 s в общем окне 180 s.

    Разнесение RA на 0.0002 rad требует реального разворота SOAP. Длинный
    научный обзор строится теми же действиями с собственными входами.
    """
    import math
    from copy import deepcopy
    from planner.domain import Goals, ScheduleCandidate
    from planner.plugins.scheduler.spacecraft.spacecraft_mission import spectral_survey_intent

    scenario = build_spacecraft_input(scan_count=1).scenario
    scenario.horizon_s, scenario.time_quantum_s = (180.0, 1.0)
    scenario.config["resources"] = resource_inputs(scenario.horizon_s)
    scenario.config["soap_payload"]["simulation"]["output_step"] = 1.0
    scenario.config["transition"].update(
        max_native_evaluations=300, idle_hold_parameters={"additional_power_w": 20.0}
    )
    center = scenario.config["sources"][0]
    sources = [
        {
            **deepcopy(center),
            "source_id": f"synthetic-survey-{i:02}",
            "ra_rad": (center["ra_rad"] + i * 0.0002) % (2 * math.pi),
            "mode": "spectral_survey",
            "priority": 1.0,
            "scientific_value": 1.0,
            "urgency": 0.0,
            "provenance": {
                "synthetic": True,
                "construction": "explicit_RA_offsets_rad",
                "offset_rad": i * 0.0002,
                "not_a_measured_source_catalogue": True,
            },
        }
        for i in range(3)
    ]
    scenario.config["sources"] = sources
    contract = {
        "required_exposure_s": 10.0,
        "roll_rad": 0.0,
        "pointing_tolerance_rad": 0.0001,
        "partial_science_allowed": False,
        "flag_is_calibration_needed": False,
        "instrument": {
            "name": "synthetic-survey-receiver",
            "provenance": {"synthetic": True},
            "exclusive_resources": ["sd-receiver"],
            "additional_power_w": 20.0,
            "bands": ["GP2"],
            "recording_streams": [
                {
                    "sample_rate_hz": 4000000000.0,
                    "bits_per_sample": 2,
                    "streams": 1,
                    "representation": "real",
                    "group_fractions": [1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
                }
            ],
        },
    }
    survey = spectral_survey_intent(
        scenario,
        sources,
        name="spectral-survey",
        start_s=0.0,
        end_s=scenario.horizon_s,
        contracts={source["source_id"]: deepcopy(contract) for source in sources},
        orientation={"telescope_axis_body": [1.0, 0.0, 0.0], "reference_axis_body": [0.0, 0.0, 1.0]},
    )
    goals = survey.goals.get_items()
    initial = [
        {goal.name: float(20 + i * 50) for i, goal in enumerate(order)}
        for order in (goals, list(reversed(goals)))
    ]
    mission = ScheduleCandidate(
        name="survey-mission", scenario=scenario.clone(), goals=Goals(name="mission-goals")
    )
    return (mission, survey, initial)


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


class NativeSurveyRecorder:
    """Сохраняет receipts настоящего SOAP, не подменяя длительность или состояние."""

    def __init__(self, progress_path, cache_directory):
        import hashlib
        import os
        from planner.plugins.twin.spacecraft.soap_storage import catalogue_root

        inputs = (catalogue_root() / "Files").resolve(strict=True)
        # Повтор использует прежнюю history. При переносе каталога таблиц файлы
        # прежнего опыта сохраняются, новый запуск получает свою history.
        input_location = hashlib.sha256(os.fsencode(inputs)).hexdigest()[:16]
        native = Path(cache_directory) / ("soap-" + input_location)
        native.mkdir(parents=True, exist_ok=True)
        link = native / "Files"
        try:
            link.symlink_to(inputs, target_is_directory=True)
        except FileExistsError:
            if not link.is_symlink() or link.resolve() != inputs:
                raise ValueError("Представление таблиц в каталоге кэша SOAP изменилось")
        self.simulator = CachedSoapSimulator(SoapSimulator(data_root=native, auto_update=False), cache_directory)
        self.twin, self.probes, self.progress_path = (SoapTwin(self.simulator), [], progress_path)

    def simulate_nominal(self, schedule, seed=42):
        start = time.monotonic()
        result = self.twin.simulate_nominal(schedule, seed)
        row = {
            "probe": len(self.probes) + 1,
            "seed": seed,
            "horizon_s": schedule.scenario.horizon_s,
            "actions": len(schedule.actions),
            "success": result.success,
            "elapsed_s": time.monotonic() - start,
            "violations": sorted({v.code for v in result.feedback.violations}),
            "native_cache_hit": self.simulator.last_hit,
            "run_id": native_result_view(result.provenance["soap_result"])["run_id"],
        }
        self.probes.append(row)
        with self.progress_path.open("a") as stream:
            stream.write(json.dumps(row) + "\n")
        print(json.dumps(row), flush=True)
        return result


def main(output, *, cache_directory=None):
    """Все рестарты, финальное исполнение и сдвинутый блок проверяются отдельно."""
    output.parent.mkdir(parents=True, exist_ok=True)
    progress_path = output.with_suffix(".probes.jsonl")
    if progress_path.exists():
        raise FileExistsError(f"Сохраните прежний журнал или выберите другой output: {progress_path}")
    mission, survey, initial = build_survey_input()
    cache_directory = cache_directory or output.parent / "survey-soap-cache"
    recorder = NativeSurveyRecorder(progress_path, cache_directory)
    started = time.monotonic()
    plan = plan_spectral_survey(
        mission, survey, restarts=2, initial_starts_s=initial, spacecraft_twin=recorder
    )
    require_checked(plan)
    recorder.simulator.enabled = False
    execution = recorder.simulate_nominal(plan)
    assert execution.success
    dataset = SingleDishObservationEngine().generate(execution)
    science = SingleDishScienceEngine().infer(dataset)
    point_count = len(survey.goals.get_items())
    assert science.metrics["completion_by_survey"][survey.name]["completed_points"] == point_count
    block = spectral_survey_block(plan, survey.name, start_s=0.0, end_s=150.0)
    block.name = survey.name + "-block"
    inserted = insert_block(mission, block, 0.0, {}, name="survey-block-plan")
    moved = move_block(inserted, block.name, 10.0, {}, name="survey-shifted")
    checked = check_schedule(moved, dynamics=True, spacecraft_twin=recorder)
    require_checked(checked)
    resources = execution.final_state["resources"]
    receipt = {
        "status": plan.status,
        "twin_success": execution.success,
        "elapsed_s": time.monotonic() - started,
        "survey_search": plan.diagnostics["survey_search"],
        "science_metrics": science.metrics,
        "science_fidelity": science.fidelity,
        "block_duration_s": block.contract.duration["nominal"],
        "point_count": len(block.children),
        "shifted_block_status": checked.status,
        "block_shift_s": 10.0,
        "final_resources": resources,
        "probes": recorder.probes,
        "soap_result": native_result_view(execution.provenance["soap_result"]),
        "native_cache": {
            "directory": str(cache_directory),
            "hits": recorder.simulator.hits,
            "misses": recorder.simulator.misses,
            "final_checks_fresh": True,
        },
        "actions": [
            {"goal_id": a.goal_id, "kind": a.kind, "start_s": a.start_s, "duration_s": a.duration_s}
            for a in sorted(plan.actions, key=lambda a: a.start_s)
        ],
        "applicability": [
            "synthetic three-point field; not full mission catalogue",
            "sampled SOAP pointing and explicit resource coefficients",
            "exposure completion; no spectral sensitivity model",
        ],
    }
    project = MissionProject(name="native-survey")
    for item in (mission, survey, plan, execution, dataset, science, block, checked):
        project.add_item(item)
    project_path = output.with_suffix(".project.json")
    project_path.write_text(json.dumps(project.to_dict(), ensure_ascii=False))
    receipt["project_file"] = str(project_path)
    output.write_text(json.dumps(receipt, ensure_ascii=False, indent=2))
    print(
        json.dumps(
            {
                "output": str(output),
                "status": plan.status,
                "completed_points": point_count,
                "block_duration_s": receipt["block_duration_s"],
                "elapsed_s": receipt["elapsed_s"],
            }
        ),
        flush=True,
    )
    return receipt


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("build/certification/survey-native.json"))
    parser.add_argument(
        "--write-inputs", type=Path, help="Только сохранить intent.json и attributes.json для MSB worker"
    )
    parser.add_argument(
        "--cache-directory", type=Path, help="Cache проверенных native артефактов между попытками"
    )
    args = parser.parse_args()
    if args.write_inputs:
        args.write_inputs.mkdir(parents=True, exist_ok=True)
        _, survey, initial = build_survey_input()
        (args.write_inputs / "intent.json").write_text(
            json.dumps(survey.to_dict(), ensure_ascii=False, indent=2)
        )
        (args.write_inputs / "attributes.json").write_text(
            json.dumps({"restarts": 2, "initial_starts_s": initial}, indent=2)
        )
    else:
        main(args.output, cache_directory=args.cache_directory)
