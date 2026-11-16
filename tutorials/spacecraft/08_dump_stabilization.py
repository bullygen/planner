"""L2–L3: измеренный импульс → длительность стабилизации → GDS repair → исполнение.

Синтетический native КА, 140 s и одна экспозиция 3 s. Проверяем проектное
правило и причинный пересчёт, не научную достаточность такой экспозиции.
"""

from mission_planner.domain.simulation import native_result_view
import argparse
import json
from pathlib import Path
from mission_planner.domain import Action, MissionProject, ScheduleCandidate
from mission_planner.domain.plans import require_checked
from mission_planner.plugins.scheduler.checker import check_schedule
from mission_planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
from mission_planner.plugins.twin.spacecraft.soap_twin import SoapTwin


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


def build_propulsion_input(*, stabilization_s=70.0):
    """Синтетическая разгрузка и короткая экспозиция; не flight hardware profile.

    Начальные 70 s намеренно могут оказаться недостаточными по native Δv:
    это пример обратной связи, а не заранее правильного расписания.
    """
    from mission_planner.plugins.scheduler.spacecraft.propulsion_actions import dump_and_stabilize
    import numpy as np
    from mission_planner.domain import TimeWindow

    source = build_spacecraft_input(exposure_s=3.0, scan_count=1)
    source.name = "dump-stabilization-demo"
    source.scenario.horizon_s = 140.0
    config = source.scenario.config
    payload = config["soap_payload"]
    payload["simulation"].update(interval=140.0, step=0.25, output_step=0.25)
    payload["forces"] = {key: False for key in payload["forces"]}
    wheel = payload["control_systems"]["reaction_wheels"]["parameters"][0]
    wheel.update(initial_speed=[100.0, -50.0, 25.0, -75.0], dump_speed=0.2)
    engines = []
    for axis in range(3):
        for lever in (-1.0, 1.0):
            for exhaust in (-1.0, 1.0):
                r, ve = (np.zeros(3), np.zeros(3))
                r[(axis + 2) % 3], ve[(axis + 1) % 3] = (lever, 2000.0 * exhaust)
                engines.append(
                    {
                        "position": r.tolist(),
                        "effective_exhaust_velocity_body_m_s": ve.tolist(),
                        "propellant_mass_kg": 2.0,
                        "max_thrust_n": 2.0,
                    }
                )
    payload["control_systems"]["pulse_engines"] = {"count": len(engines), "parameters": engines}
    config["resources"] = resource_inputs(140.0)
    config["resources"].update(initial_propellant_kg=24.0, propellant_reserve_kg=1.0)
    goals, constraints = dump_and_stabilize(
        name="recovery",
        window=TimeWindow(name="recovery", start_s=1.0, end_s=120.0),
        dump_duration_s=20.0,
        stabilization_duration_s=stabilization_s,
        policy={"offset_s": 70.0, "slope_s_per_mm_s": 14.0},
        delta_v_measure="total",
        target_quaternion_wxyz=payload["spacecraft"]["quaternion"],
        pointing_tolerance_rad=1e-05,
        wheel_residual_limits_nms=[1e-06] * 4,
        angular_rate_limit_rad_s=1e-07,
        dump_power_w=0.0,
        stabilization_power_w=0.0,
    )
    goals.get("recovery:dump").windows = [TimeWindow(name="dump", start_s=1.0, end_s=21.0)]
    science = source.goals.get_items()[0].clone()
    science.windows = [TimeWindow(name="science", start_s=120.0, end_s=123.0)]
    goals.add(science)
    config["constraints"] = constraints
    source.goals = goals
    return source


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


def main(output):
    """70 s отвергаются, измеренное требование передаётся в repair и повторно проверяется."""
    source = build_propulsion_input(stabilization_s=70.0)
    actions = [
        Action(
            name=g.name,
            goal_id=g.name,
            target_id=g.target_id,
            kind=g.kind,
            start_s=start,
            duration_s=g.duration_s,
            resources=g.resources,
            parameters=g.parameters,
        )
        for g, start in zip(source.goals.get_items(), [1.0, 21.0, 120.0])
    ]
    initial = check_schedule(
        ScheduleCandidate(
            name="before-recovery-repair", scenario=source.scenario, goals=source.goals, actions=actions
        )
    )
    require_checked(initial)
    twin = SoapTwin()
    first = twin.simulate_nominal(initial)
    receipt = {
        "initial_success": first.success,
        "initial_violations": [v.to_dict() for v in first.feedback.violations],
        "initial_durations": first.feedback.realized_durations,
        "initial_measurements": first.final_state.get("momentum_dumps"),
        "initial_soap_result": native_result_view(first.provenance["soap_result"]),
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(receipt, ensure_ascii=False, indent=2))
    assert not first.success and "STABILIZATION_TOO_SHORT" in {v.code for v in first.feedback.violations}
    assert not any((a.parameters.get("produces_observations") for a in first.executed_actions))
    required = first.feedback.realized_durations["recovery:stabilize"]
    assert required > 70.0
    repaired = GdsScheduler(spacecraft_twin=twin).repair(initial, first.feedback)
    receipt.update(
        repaired_status=repaired.status, repaired_violations=[v.to_dict() for v in repaired.violations]
    )
    output.write_text(json.dumps(receipt, ensure_ascii=False, indent=2))
    require_checked(repaired)
    result = twin.simulate_nominal(repaired)
    receipt.update(
        native_success=result.success,
        final_state=result.final_state,
        actions=[a.to_dict() for a in repaired.actions],
        executed=[a.name for a in result.executed_actions],
        feedback=result.feedback.to_dict(),
        final_soap_result=native_result_view(result.provenance["soap_result"]),
        applicability=[
            "synthetic 140 s native spacecraft, one 3 s exposure",
            "explicit dump, native duration feedback and real GDS repair",
            "project stabilization law; no valve or structural vibration simulation",
            "automatic insertion before wheel saturation is a separate scheduler operation",
        ],
    )
    output.write_text(json.dumps(receipt, ensure_ascii=False, indent=2))
    assert result.success, receipt["feedback"]
    assert next((a.duration_s for a in repaired.actions if a.kind == "stabilize_after_dump")) >= required
    assert len([a for a in result.executed_actions if a.parameters.get("produces_observations")]) == 1
    assert result.final_state["momentum_dumps"][0]["complete"]
    project = MissionProject(name="dump-stabilization")
    checked_short = check_schedule(initial, dynamics=True, spacecraft_twin=twin)
    checked_short.name = "checked-short-stabilization"
    assert (
        checked_short.diagnostics["dynamic_feedback"]["realized_durations"]["recovery:stabilize"] == required
    )
    for item in (initial, first, checked_short, repaired, result):
        project.add_item(item)
    output.with_suffix(".project.json").write_text(json.dumps(project.to_dict(), ensure_ascii=False))
    print(
        json.dumps(
            {
                "repaired_status": repaired.status,
                "native_success": result.success,
                "required_stabilization_s": required,
                "propellant_kg": result.final_state["resources"]["propellant_kg"],
            }
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output", type=Path, default=Path("build/certification/dump-stabilization-native.json")
    )
    main(parser.parse_args().output)
