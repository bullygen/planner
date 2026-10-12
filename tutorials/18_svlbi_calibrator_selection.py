"""L2–L4 КРСДБ: каталог → native перенаведение → сканы → visibility/image.

Все источники, измерения каталога и SEFD синтетические. Измеренная длительность
разворота получена SOAP; точность переноса фаз/амплитуд этот пример не измеряет.
"""

import argparse
import json
from pathlib import Path

from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import MissionProject
from mission_planner.domain.plans import require_checked
from mission_planner.plugins.science.svlbi import VisibilityObservationEngine
from mission_planner.scenarios.svlbi import catalogue_demo_intent
from mission_planner.storage.local_project_store import ProjectStore, digest
from mission_planner.storage.payloads import externalize


def main(output):
    intent = catalogue_demo_intent()
    project = MissionProject(name="svlbi-calibrator-selection")
    project.add_item(intent)
    planner = MissionPlanner(project)
    schedule = planner.schedule(intent)
    receipt = {"status": schedule.status, "violations": [v.to_dict() for v in schedule.violations],
        "selection": schedule.diagnostics.get("svlbi_calibration_selection"), "intent_hash": digest(intent.to_dict())}
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(receipt, ensure_ascii=False, indent=2))
    require_checked(schedule)
    selected = next(a for a in schedule.actions if a.kind == "calibration_scan")
    assert selected.target_id == "synthetic-near"
    trials = receipt["selection"]["attempts"]
    assert len(trials) == 2 and all(t["status"] == "FEASIBLE" for t in trials)
    assert trials[0]["slew_s"] < trials[1]["slew_s"]
    execution = planner.simulate(schedule)
    assert execution.success, [v.to_dict() for v in execution.feedback.violations]
    dataset = planner.synthesize(execution)
    science = planner.infer(dataset)
    assert len(dataset.records) == 18
    altered = execution.clone()
    altered.executed_actions = [a for a in altered.executed_actions if a.goal_id != selected.goal_id]
    altered.success = False
    assert not VisibilityObservationEngine().generate(altered).records
    receipt.update(native_success=execution.success, soap_result=execution.provenance["soap_result"],
        schedule_hash=schedule.checked_hash, actions=[a.to_dict() for a in schedule.actions],
        selected_evidence=schedule.diagnostics["svlbi_calibration_evidence"],
        nominal_visibilities=len(dataset.records), missing_calibration_visibilities=0, science_metrics=science.metrics,
        msb_journal_entries=len(planner.journal.entries),
        applicability=["180 s synthetic scenario, genuine GDS/SOAP runs for both candidates",
            "three ground stations visible for science triplet and chosen calibration",
            "catalogue values are fixtures, not downloaded ALMA measurements",
            "post-execution calibration mask removal, not hardware fault dynamics",
            "ideal post-calibration covariance in sandbox; no estimated gain transfer",
            "not multiday or flight/scientific acceptance"])
    store = ProjectStore(output.with_suffix(".store"))
    project_id = "svlbi-calibrators"
    if not store.project_path(project_id).exists():
        store.create(project_id, "Выбор калибратора КРСДБ")
    bundle_project = MissionProject(name=project_id)
    bundle_project.create_item()
    bundle_project.get_item("metadata").title = "Выбор калибратора КРСДБ"
    for item in (intent, schedule, execution, dataset, science):
        bundle_project.add_item(externalize(item, store, project_id))
    store.save(project_id, bundle_project)
    bundle = output.with_suffix(".tar.gz")
    store.export_bundle(project_id, bundle)
    receipt["portable_bundle"] = str(bundle)
    output.write_text(json.dumps(receipt, ensure_ascii=False, indent=2))
    print(json.dumps({k: receipt[k] for k in ("status", "native_success", "selection", "nominal_visibilities", "science_metrics")}, ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("build/certification/svlbi-calibrator-selection.json"))
    main(parser.parse_args().output)
