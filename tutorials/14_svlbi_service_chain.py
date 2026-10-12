"""КРСДБ: GDS → SOAP, явное обслуживание 1 s, калибровки и L4 masks.

Синтетический приёмник/массив/источник: проверка исполнения цепочки,
не научная приёмка трёх суток M87*. Калибратор учебный, совпадает с target.
"""

import argparse
import json
from pathlib import Path

from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import MissionProject
from mission_planner.domain.plans import require_checked
from mission_planner.plugins.science.svlbi import VisibilityObservationEngine
from mission_planner.scenarios.svlbi import demo_intent
from mission_planner.storage.local_project_store import digest


def main(output):
    """Восемь service по 1 s, шесть science и две калибровки по 10 s."""
    intent = demo_intent(scan_count=6, service_s=1.)
    project = MissionProject(name="svlbi-service-chain")
    project.add_item(intent)
    planner = MissionPlanner(project)
    schedule = planner.schedule(intent)
    output.parent.mkdir(parents=True, exist_ok=True)
    receipt = {"status": schedule.status, "violations": [v.to_dict() for v in schedule.violations],
               "intent_hash": digest(intent.to_dict()), "schedule_hash": schedule.checked_hash}
    output.write_text(json.dumps(receipt, indent=2, ensure_ascii=False))
    require_checked(schedule)
    execution = planner.simulate(schedule)
    receipt.update(native_success=execution.success, soap_result=execution.provenance["soap_result"],
                   execution_violations=[v.to_dict() for v in execution.feedback.violations])
    output.write_text(json.dumps(receipt, indent=2, ensure_ascii=False))
    assert execution.success, receipt["execution_violations"]
    services = [a for a in execution.executed_actions if a.kind == "service_scan"]
    assert len(services) == 8 and all(a.duration_s == 1 for a in services)
    data = planner.synthesize(execution)
    science = planner.infer(data)
    observer = VisibilityObservationEngine()
    nominal = len(data.records)
    assert nominal == 36
    changed = execution.clone()
    failed = services[3]  # обслуживание первой calibration
    changed.executed_actions = [a for a in changed.executed_actions if a.name != failed.name]
    changed.success = False
    partial = observer.generate(changed)
    assert len(partial.records) == nominal // 2
    affected = {a.name for a in schedule.actions if a.kind == "science_scan" and a.parameters["scan_index"] < 3}
    assert not affected.intersection(r["scan_id"] for r in partial.records)
    receipt.update(service_count=len(services), service_duration_s=1., science= science.metrics,
        nominal_visibilities=nominal, missing_calibration_service_visibilities=len(partial.records),
        fault_injection={"kind": "post_execution_mask_removal", "action": failed.name,
                         "native_fault_dynamics_simulated": False},
        applicability=["real native SOAP/GDS and explicit 1-second service",
                       "synthetic co-located calibrator; no fitted calibration transfer",
                       "mask fault injection tests L4 dependencies, not hardware fault response",
                       "short session; not 2-3 day or flight acceptance"],
        resources=execution.final_state["resources"], msb_journal_entries=len(planner.journal.entries))
    output.with_suffix(".project.json").write_text(json.dumps(project.to_dict(), ensure_ascii=False))
    output.write_text(json.dumps(receipt, indent=2, ensure_ascii=False))
    print(json.dumps({k: receipt[k] for k in ("status", "native_success", "service_count", "nominal_visibilities",
                                            "missing_calibration_service_visibilities", "science")}, ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("build/certification/svlbi-service-chain.json"))
    main(parser.parse_args().output)
