"""L2–L3: измеренный импульс, длительность стабилизации, GDS repair, исполнение.

Синтетический native КА, 140 s и одна экспозиция 3 s. Проверяем проектное
правило и причинный пересчёт, не научную достаточность такой экспозиции.
"""

from planner.domain.simulation import native_result_view
import argparse
import json
from pathlib import Path
from planner.domain import Action, MissionProject, ScheduleCandidate
from planner.domain.plans import require_checked
from planner.plugins.scheduler.checker import check_schedule
from planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
from planner.plugins.twin.spacecraft.soap_twin import SoapTwin
from planner.presets.spacecraft import build_spacecraft_input, resource_inputs


def build_propulsion_input(*, stabilization_s=70.0):
    """Синтетическая разгрузка и короткая экспозиция; не flight hardware profile.

    Начальные 70 s намеренно могут оказаться недостаточными по native Δv:
    это пример обратной связи, а не заранее правильного расписания.
    """
    from planner.plugins.scheduler.spacecraft.propulsion_actions import dump_and_stabilize
    import numpy as np

    source = build_spacecraft_input(exposure_s=3.0, scan_count=1)
    source.name = "dump-stabilization-demo"
    source.snapshot.horizon_s = 140.0
    config = source.snapshot.config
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
    science = source.goals.get_items()[0].clone()
    constraints.append({"name": "observe-after-recovery", "kind": "hard", "approval_state": "draft",
                        "expression": {"kind": "precedence", "before": "recovery:stabilize",
                                       "after": science.name, "min_gap_s": 0.}})
    goals.add(science)
    config["constraints"] = constraints
    source.goals = goals
    return source


# Параметры питания, накопителей, тепловой модели и топлива:
# battery: заряд/ёмкость/резерв в Ah, напряжение в V, КПД безразмерны;
# storage: ёмкости в byte, mapping связывает полосы приёмников с накопителями;
# formatter/base_power_w: мощности в W; числа здесь — явные допущения примера;
# solar_array: эффективная электрическая площадь 8.17 m^2 задана отдельно
# от геометрических панелей SOAP; для своего аппарата согласуйте эти входы.
# thermal: температуры K, теплоёмкость J/K, площадь радиатора m^2, потоки W;
# initial_propellant_kg/propellant_reserve_kg: начальная масса и резерв топлива.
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
            name="before-recovery-repair", snapshot=source.snapshot, goals=source.goals, actions=actions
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
    assert not first.success and "1315_STABILIZATION_TOO_SHORT" in {v.code for v in first.feedback.violations}
    assert not any((a.parameters.get("produces_observations") for a in first.executed_actions))
    required = first.feedback.realized_durations["recovery:stabilize"]
    assert required > 70.0
    repaired = GdsScheduler(twin=twin).repair(initial, first.feedback)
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
    checked_short = check_schedule(initial, dynamics=True, twin=twin)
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
