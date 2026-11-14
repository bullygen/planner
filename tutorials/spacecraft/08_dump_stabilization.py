"""L2–L3: измеренный импульс → длительность стабилизации → GDS repair → исполнение.

Синтетический native КА, 140 s и одна экспозиция 3 s. Проверяем проектное
правило и причинный пересчёт, не научную достаточность такой экспозиции.
"""

import argparse
import json
from pathlib import Path

from mission_planner.domain import Action, MissionProject, ScheduleCandidate
from mission_planner.domain.plans import require_checked
from mission_planner.plugins.scheduler.checker import check_schedule
from mission_planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
from mission_planner.plugins.twin.spacecraft.soap_twin import SoapTwin
from mission_planner.scenarios.spacecraft.spacecraft_propulsion import demo_intent


def main(output):
    """70 s отвергаются, измеренное требование передаётся в repair и повторно проверяется."""
    source = demo_intent(stabilization_s=70.)
    actions = [Action(name=g.name, goal_id=g.name, target_id=g.target_id, kind=g.kind,
                      start_s=start, duration_s=g.duration_s, resources=g.resources, parameters=g.parameters)
               for g, start in zip(source.goals.get_items(), [1., 21., 120.])]
    initial = check_schedule(ScheduleCandidate(name="before-recovery-repair", scenario=source.scenario,
                                              goals=source.goals, actions=actions))
    require_checked(initial)
    twin = SoapTwin()
    first = twin.simulate_nominal(initial)
    receipt = {"initial_success": first.success, "initial_violations": [v.to_dict() for v in first.feedback.violations],
               "initial_durations": first.feedback.realized_durations, "initial_measurements": first.final_state.get("momentum_dumps"),
               "initial_soap_result": first.provenance["soap_result"]}
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(receipt, ensure_ascii=False, indent=2))
    assert not first.success and "STABILIZATION_TOO_SHORT" in {v.code for v in first.feedback.violations}
    assert not any(a.parameters.get("produces_observations") for a in first.executed_actions)
    required = first.feedback.realized_durations["recovery:stabilize"]
    assert required > 70.
    repaired = GdsScheduler(spacecraft_twin=twin).repair(initial, first.feedback)
    receipt.update(repaired_status=repaired.status, repaired_violations=[v.to_dict() for v in repaired.violations])
    output.write_text(json.dumps(receipt, ensure_ascii=False, indent=2))
    require_checked(repaired)
    result = twin.simulate_nominal(repaired)
    receipt.update(native_success=result.success, final_state=result.final_state,
                   actions=[a.to_dict() for a in repaired.actions], executed=[a.name for a in result.executed_actions],
                   feedback=result.feedback.to_dict(), final_soap_result=result.provenance["soap_result"],
                   applicability=["synthetic 140 s native spacecraft, one 3 s exposure",
                       "explicit dump, native duration feedback and real GDS repair",
                       "project stabilization law; no valve or structural vibration simulation",
                       "automatic insertion before wheel saturation is a separate scheduler operation"])
    output.write_text(json.dumps(receipt, ensure_ascii=False, indent=2))
    assert result.success, receipt["feedback"]
    assert next(a.duration_s for a in repaired.actions if a.kind == "stabilize_after_dump") >= required
    assert len([a for a in result.executed_actions if a.parameters.get("produces_observations")]) == 1
    assert result.final_state["momentum_dumps"][0]["complete"]
    project = MissionProject(name="dump-stabilization")
    checked_short = check_schedule(initial, dynamics=True, spacecraft_twin=twin)
    checked_short.name = "checked-short-stabilization"
    assert checked_short.diagnostics["dynamic_feedback"]["realized_durations"]["recovery:stabilize"] == required
    for item in (initial, first, checked_short, repaired, result):
        project.add_item(item)
    output.with_suffix(".project.json").write_text(json.dumps(project.to_dict(), ensure_ascii=False))
    print(json.dumps({"repaired_status": repaired.status, "native_success": result.success,
                      "required_stabilization_s": required, "propellant_kg": result.final_state["resources"]["propellant_kg"]}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("build/certification/dump-stabilization-native.json"))
    main(parser.parse_args().output)
