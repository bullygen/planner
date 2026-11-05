"""L3 spacecraft/svlbi: native разгрузка → реальный ресурсный расход топлива.

Синтетические сопла/маховики; внешние силы выключены для проверки балансов.
Это инженерный прогон 114 s с разгрузкой и стабилизацией, без наблюдений.
План задан явно, чтобы результат LP не зависел от выбора расписания GDS.
"""

import argparse
import json
from pathlib import Path

import numpy as np

from mission_planner.domain import Action, Goals, ObservationGoal, ScheduleCandidate, TimeWindow
from mission_planner.domain.plans import require_checked
from mission_planner.plugins.scheduler.checker import check_schedule
from mission_planner.plugins.twin.spacecraft.soap_twin import SoapTwin
from mission_planner.scenarios.spacecraft.spacecraft import demo_intent
from mission_planner.scenarios.spacecraft.spacecraft_propulsion import dump_and_stabilize
from mission_planner.scenarios.svlbi import demo_resources


def main(output):
    """Сравнить L3 остаток с cumulative native kg и сохранить паспорт запуска."""
    source = demo_intent(exposure_s=3., scan_count=1)
    source.scenario.horizon_s = 114.
    config = source.scenario.config
    payload = config["soap_payload"]
    payload["simulation"].update(interval=114., step=.25, output_step=.25)
    payload["forces"] = {key: False for key in payload["forces"]}
    wheel = payload["control_systems"]["reaction_wheels"]["parameters"][0]
    wheel.update(initial_speed=[100., -50., 25., -75.], dump_speed=.2)
    engines = []
    for axis in range(3):
        for lever_sign in (-1., 1.):
            for exhaust_sign in (-1., 1.):
                r, ve = np.zeros(3), np.zeros(3)
                r[(axis + 2) % 3], ve[(axis + 1) % 3] = lever_sign, 2000. * exhaust_sign
                engines.append({"position": r.tolist(), "effective_exhaust_velocity_body_m_s": ve.tolist(),
                                "propellant_mass_kg": 2., "max_thrust_n": 2.})
    payload["control_systems"]["pulse_engines"] = {"count": len(engines), "parameters": engines}
    config["resources"] = demo_resources(114.)
    config["resources"].update(initial_propellant_kg=24., propellant_reserve_kg=1.)
    goals, actions = Goals(name="propulsion-check"), []
    for name, kind, native_kind, start, duration in [
        ("initial-hold", "attitude_hold", "stop", 0., 1.),
        ("terminal-hold", "attitude_hold", "stop", 111., 3.),
    ]:
        parameters = {"soap": {"kind": native_kind}, "produces_observations": False,
                      "additional_power_w": 0.}
        goals.add(ObservationGoal(name=name, kind=kind, target_id="body", duration_s=duration,
            windows=[TimeWindow(name=name, start_s=start, end_s=start + duration)],
            resources=["spacecraft"], parameters=parameters))
        actions.append(Action(name=name, goal_id=name, kind=kind, target_id="body", start_s=start,
            duration_s=duration, resources=["spacecraft"], parameters=parameters))
    recovery, constraints = dump_and_stabilize(name="recovery", window=TimeWindow(name="recovery", start_s=1., end_s=111.),
        dump_duration_s=20., stabilization_duration_s=90., policy="nominal", delta_v_measure="total",
        target_quaternion_wxyz=payload["spacecraft"]["quaternion"], pointing_tolerance_rad=1e-5,
        wheel_residual_limits_nms=[1e-6]*4, angular_rate_limit_rad_s=1e-7, dump_power_w=0., stabilization_power_w=0.)
    for start, goal in zip([1., 21.], recovery.get_items()):
        goals.add(goal)
        actions.append(Action(name=goal.name, goal_id=goal.name, kind=goal.kind, target_id=goal.target_id,
            start_s=start, duration_s=goal.duration_s, resources=goal.resources, parameters=goal.parameters))
    config["constraints"] = constraints
    actions.sort(key=lambda a: a.start_s)
    plan = check_schedule(ScheduleCandidate(name="propulsion-check", scenario=source.scenario,
                                           goals=goals, actions=actions))
    require_checked(plan)
    result = SoapTwin().simulate_nominal(plan)
    receipt = {"status": plan.status, "native_success": result.success,
               "violations": [v.to_dict() for v in result.feedback.violations],
               "soap_result": result.provenance["soap_result"], "final_state": result.final_state,
               "applicability": ["synthetic 114 s engineering rollout; external forces disabled",
                   "no science, no hardware impulse-bit/valve model, no automatic dump insertion",
                   "zero extra electric load is a test input, not measured engine dissipation"]}
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(receipt, ensure_ascii=False, indent=2))
    assert result.success, receipt["violations"]
    native = [r for r in result.telemetry if r.get("table") == "telemetry"]
    used = native[-1]["propellant_used_kg"]
    resource = result.final_state["resources"]
    assert used > 0 and abs(resource["propellant_kg"] - (24. - used)) < 1e-12
    assert resource["propellant_source"] == "soap_native"
    assert max(abs(v) for v in result.final_state["wheel_momenta_nms"]) < 1e-8
    receipt.update(propellant_used_kg=used, resource_propellant_kg=resource["propellant_kg"],
                   delta_v_icrf_m_s=[native[-1]["delta_v_" + a + "_m_s"] for a in "xyz"])
    output.write_text(json.dumps(receipt, ensure_ascii=False, indent=2))
    print(json.dumps({k: receipt[k] for k in ("status", "native_success", "propellant_used_kg", "resource_propellant_kg")}, ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("build/certification/native-propulsion-l3.json"))
    main(parser.parse_args().output)
