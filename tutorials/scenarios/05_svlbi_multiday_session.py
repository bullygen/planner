"""Полный трёхсуточный КРСДБ: GDS по окнам → native SOAP → visibility/image.

На вход подаётся JSON-паспорт с epoch_utc, каталоговым target и prepared_orbit.
В prepared_orbit нужны path к фактическому OEM с шагом 1 s, initial_state_vector
и provenance с SHA256, возвращаемые prepare_orbit_file из Python API адаптера.
Промежуточный MissionProgress сохраняется после каждого окна; --resume
продолжает только тот же неизменённый intent. Учебные приборные параметры
не превращают прогон в flight/scientific acceptance.
"""

import argparse
import json
import time
from pathlib import Path

from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import MissionProgress, MissionProject
from mission_planner.domain.plans import require_checked
from mission_planner.plugins.outer.svlbi import allocate_session
from mission_planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
from mission_planner.plugins.scheduler.mission import refine_next_window
from mission_planner.plugins.scheduler.svlbi_windows import session_hierarchy
from mission_planner.plugins.twin.spacecraft.soap_twin import SoapTwin
from mission_planner.scenarios.svlbi_session import multiday_demo_intent
from mission_planner.storage.local_project_store import ProjectStore, atomic_json, digest
from mission_planner.storage.payloads import externalize, hydrate


def main(orbit_path, output, resume=False, max_windows=None, *, shared_bus_capacity_bps):
    intent = multiday_demo_intent(json.loads(orbit_path.read_text()), shared_bus_capacity_bps=shared_bus_capacity_bps)
    allocation = allocate_session(intent, intent.scenario.config["session_windows"])
    store = ProjectStore(output.with_suffix(".store"))
    project_id = "svlbi-multiday"
    if not store.project_path(project_id).exists():
        store.create(project_id, "Трёхсуточный КРСДБ сеанс")
    progress_path = output.with_suffix(".progress.json")
    progress = MissionProgress.from_dict(json.loads(progress_path.read_text())) if resume else None
    twin, started = SoapTwin(), time.perf_counter()
    scheduler = GdsScheduler(twin)
    output.parent.mkdir(parents=True, exist_ok=True)
    for index in range(len(progress.processed_window_ids) if progress else 0, len(allocation.windows)):
        print(json.dumps({"starting_window": allocation.windows[index]["window_id"], "index": index}, ensure_ascii=False), flush=True)
        progress = refine_next_window(allocation, scheduler, twin, progress=progress)
        # Предыдущему prefix нужны действия/цели/hash; тяжёлая телеметрия
        # хранится в SHA256 blobs и не копируется через каждый следующий GDS.
        progress = externalize(progress, store, project_id)
        atomic_json(progress_path, progress.to_dict())
        entry = progress.history[-1]
        print(json.dumps(entry, ensure_ascii=False), flush=True)
        if progress.status == "REPAIR_REQUIRED" or max_windows is not None and index + 1 >= max_windows:
            break
    receipt = {"status": progress.status, "history": progress.history,
        "validated_until_s": progress.provenance["validated_until_s"], "full_horizon_s": intent.scenario.horizon_s,
        "intent_hash": digest(intent.to_dict()), "elapsed_this_invocation_s": time.perf_counter()-started,
        "max_gds_grid_cells": max(h["gds_grid_cells"] for h in progress.history),
        "applicability": ["real OEM, 3-day native prefix replay at 1 s", "ICRF3 calibrator coordinates, rounded ALMA site position",
            "hypothetical flux/compactness/variability, SEFD, receiver availability and downlink equipment",
            "synthetic resource/thermal coefficients and mount geometry; no confirmed mount dynamics",
            "zero EOP prior; future leap seconds unknown", "fixed input batch times; no optimum duty-cycle claim",
            "ideal post-calibration covariance; no estimated gain transfer", "not flight or scientific acceptance"]}
    if progress.status == "REPAIR_REQUIRED":
        receipt["last_attempt_diagnostics"] = progress.last_attempt.diagnostics
    output.write_text(json.dumps(receipt, ensure_ascii=False, indent=2))
    if progress.status != "REFINED":
        print(json.dumps({"status": progress.status, "receipt": str(output)}), flush=True)
        return
    schedule = hydrate(progress.schedule, store, project_id)
    require_checked(schedule)
    schedule.diagnostics["session_hierarchy"] = session_hierarchy(schedule, allocation.windows).to_dict()
    project = MissionProject(name="svlbi-multiday")
    project.add_item(intent)
    planner = MissionPlanner(project)
    execution = planner.simulate(schedule)
    receipt.update(native_success=execution.success, native_result=execution.provenance["soap_result"],
        violations=[v.to_dict() for v in execution.feedback.violations],
        actions=[a.to_dict() for a in schedule.actions], final_state=execution.final_state)
    output.write_text(json.dumps(receipt, ensure_ascii=False, indent=2))
    assert execution.success, receipt["violations"]
    dataset = planner.synthesize(execution)
    science = planner.infer(dataset)
    receipt.update(nominal_visibilities=len(dataset.records), science_metrics=science.metrics)
    bundle_project = MissionProject(name=project_id)
    bundle_project.create_item()
    for item in (intent, allocation, progress, schedule, execution, dataset, science):
        bundle_project.add_item(externalize(item, store, project_id))
    store.save(project_id, bundle_project)
    bundle = output.with_suffix(".tar.gz")
    store.export_bundle(project_id, bundle)
    receipt["portable_bundle"] = str(bundle)
    output.write_text(json.dumps(receipt, ensure_ascii=False, indent=2))
    print(json.dumps({k: receipt[k] for k in ("status", "native_success", "nominal_visibilities", "science_metrics")}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--orbit-receipt", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=Path("build/certification/svlbi-multiday.json"))
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--max-windows", type=int)
    parser.add_argument('--shared-bus-capacity-bps', type=float, required=True,
                        help='Пропускная способность общей шины из входной конфигурации проекта, bit/s')
    args = parser.parse_args()
    main(args.orbit_receipt, args.output, args.resume, args.max_windows, shared_bus_capacity_bps=args.shared_bus_capacity_bps)
