"""L3 spacecraft/svlbi: native разгрузка, реальный ресурсный расход топлива.

Синтетические сопла/маховики; внешние силы выключены для проверки балансов.
Это инженерный прогон 114 s с разгрузкой и стабилизацией, без наблюдений.
План задан явно, чтобы результат LP не зависел от выбора расписания GDS.
"""

from planner.domain.simulation import native_result_view
import argparse
import json
from pathlib import Path
import numpy as np
from planner.domain import Action, Goals, ObservationGoal, ScheduleCandidate
from planner.domain.plans import require_checked
from planner.plugins.scheduler.checker import check_schedule
from planner.plugins.twin.spacecraft.soap_twin import SoapTwin
from planner.plugins.scheduler.spacecraft.propulsion_actions import dump_and_stabilize
from planner.presets.spacecraft import build_spacecraft_input, resource_inputs


# Параметры питания, накопителей, тепловой модели и топлива:
# battery: заряд/ёмкость/резерв в Ah, напряжение в V, КПД безразмерны;
# storage: ёмкости в byte, mapping связывает полосы приёмников с накопителями;
# formatter/base_power_w: мощности в W; числа здесь — явные допущения примера;
# solar_array: эффективная электрическая площадь 8.17 m^2 задана отдельно
# от геометрических панелей SOAP; для своего аппарата согласуйте эти входы.
# thermal: температуры K, теплоёмкость J/K, площадь радиатора m^2, потоки W;
# initial_propellant_kg/propellant_reserve_kg: начальная масса и резерв топлива.
def main(output):
    """Сравнить L3 остаток с cumulative native kg и сохранить паспорт запуска."""
    source = build_spacecraft_input(exposure_s=3.0, scan_count=1)
    source.snapshot.horizon_s = 114.0
    config = source.snapshot.config
    payload = config["soap_payload"]
    payload["simulation"].update(interval=114.0, step=0.25, output_step=0.25)
    payload["forces"] = {key: False for key in payload["forces"]}
    wheel = payload["control_systems"]["reaction_wheels"]["parameters"][0]
    wheel.update(initial_speed=[100.0, -50.0, 25.0, -75.0], dump_speed=0.2)
    engines = []
    for axis in range(3):
        for lever_sign in (-1.0, 1.0):
            for exhaust_sign in (-1.0, 1.0):
                r, ve = (np.zeros(3), np.zeros(3))
                r[(axis + 2) % 3], ve[(axis + 1) % 3] = (lever_sign, 2000.0 * exhaust_sign)
                engines.append(
                    {
                        "position": r.tolist(),
                        "effective_exhaust_velocity_body_m_s": ve.tolist(),
                        "propellant_mass_kg": 2.0,
                        "max_thrust_n": 2.0,
                    }
                )
    payload["control_systems"]["pulse_engines"] = {"count": len(engines), "parameters": engines}
    config["resources"] = resource_inputs(114.0)
    config["resources"].update(initial_propellant_kg=24.0, propellant_reserve_kg=1.0)
    goals, actions = (Goals(name="propulsion-check"), [])
    for name, kind, native_kind, start, duration in [
        ("initial-hold", "attitude_hold", "stop", 0.0, 1.0),
        ("terminal-hold", "attitude_hold", "stop", 111.0, 3.0),
    ]:
        parameters = {
            "soap": {"kind": native_kind},
            "produces_observations": False,
            "additional_power_w": 0.0,
        }
        goals.add(
            ObservationGoal(
                name=name,
                kind=kind,
                target_id="body",
                duration_s=duration,
                resources=["spacecraft"],
                parameters=parameters,
            )
        )
        actions.append(
            Action(
                name=name,
                goal_id=name,
                kind=kind,
                target_id="body",
                start_s=start,
                duration_s=duration,
                resources=["spacecraft"],
                parameters=parameters,
            )
        )
    recovery, constraints = dump_and_stabilize(
        name="recovery",
        dump_duration_s=20.0,
        stabilization_duration_s=90.0,
        policy={"offset_s": 70.0, "slope_s_per_mm_s": 14.0},
        delta_v_measure="total",
        target_quaternion_wxyz=payload["spacecraft"]["quaternion"],
        pointing_tolerance_rad=1e-05,
        wheel_residual_limits_nms=[1e-06] * 4,
        angular_rate_limit_rad_s=1e-07,
        dump_power_w=0.0,
        stabilization_power_w=0.0,
    )
    for start, goal in zip([1.0, 21.0], recovery.get_items()):
        goals.add(goal)
        actions.append(
            Action(
                name=goal.name,
                goal_id=goal.name,
                kind=goal.kind,
                target_id=goal.target_id,
                start_s=start,
                duration_s=goal.duration_s,
                resources=goal.resources,
                parameters=goal.parameters,
            )
        )
    config["constraints"] = constraints
    actions.sort(key=lambda a: a.start_s)
    plan = check_schedule(
        ScheduleCandidate(name="propulsion-check", snapshot=source.snapshot, goals=goals, actions=actions)
    )
    require_checked(plan)
    result = SoapTwin().simulate_nominal(plan)
    receipt = {
        "status": plan.status,
        "native_success": result.success,
        "violations": [v.to_dict() for v in result.feedback.violations],
        "soap_result": native_result_view(result.provenance["soap_result"]),
        "final_state": result.final_state,
        "applicability": [
            "synthetic 114 s engineering rollout; external forces disabled",
            "no science, no hardware impulse-bit/valve model, no automatic dump insertion",
            "zero extra electric load is a test input, not measured engine dissipation",
        ],
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(receipt, ensure_ascii=False, indent=2))
    assert result.success, receipt["violations"]
    native = [r for r in result.telemetry if r.get("table") == "telemetry"]
    used = native[-1]["propellant_used_kg"]
    resource = result.final_state["resources"]
    assert used > 0 and abs(resource["propellant_kg"] - (24.0 - used)) < 1e-12
    assert resource["propellant_source"] == "soap_native"
    assert max((abs(v) for v in result.final_state["wheel_momenta_nms"])) < 1e-08
    receipt.update(
        propellant_used_kg=used,
        resource_propellant_kg=resource["propellant_kg"],
        delta_v_icrf_m_s=[native[-1]["delta_v_" + a + "_m_s"] for a in "xyz"],
    )
    output.write_text(json.dumps(receipt, ensure_ascii=False, indent=2))
    print(
        json.dumps(
            {
                k: receipt[k]
                for k in ("status", "native_success", "propellant_used_kg", "resource_propellant_kg")
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("build/certification/native-propulsion-l3.json"))
    main(parser.parse_args().output)
