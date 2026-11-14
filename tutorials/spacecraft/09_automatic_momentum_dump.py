"""L1–L4 spacecraft: native насыщение → автоматическая разгрузка → раннее решение L1.

140 s synthetic case с моментом солнечного давления SOAP. Предел 0.9 N m s
искусственно снижен для короткой проверки; никакого flight вывода из него нет.
Второй случай использует большой предел и Pareto fuel / native wheel margin.
L4 подтверждает только completion трёхсекундной экспозиции, не SNR/Fisher.
"""

import argparse
import json
from pathlib import Path

from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import MissionProject
from mission_planner.plugins.outer.optimization.nsga import DecisionCodec
from mission_planner.plugins.outer.optimization.nsga import OuterOptimizer
from mission_planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
from mission_planner.scenarios.spacecraft.spacecraft_propulsion import automatic_demo_intent
from mission_planner.storage.local_project_store import ProjectStore
from mission_planner.storage.payloads import externalize


def export_example(output, items):
    """Переносимый bundle с SHA blobs: полный native trace не дублируется в JSON."""
    store = ProjectStore(output.with_suffix(".store"))
    project_id = "automatic-momentum"
    if not store.project_path(project_id).exists():
        store.create(project_id, "Автоматическая разгрузка")
    project = MissionProject(name=project_id)
    project.create_item()
    project.get_item("metadata").title = "Автоматическая разгрузка"
    for item in items:
        if item.name not in {entry.name for entry in project.get_items()}:
            project.add_item(externalize(item, store, project_id))
    store.save(project_id, project)
    bundle = output.with_suffix(".tar.gz")
    store.export_bundle(project_id, bundle)
    return bundle


def main(output):
    source = automatic_demo_intent()
    # Отдельный L4 подтверждает долю экспозиции, без SNR и модели задержки.
    source.scenario.profile.observation = 'single_dish'
    source.scenario.profile.science = 'single_dish_completion'
    baseline = source.clone()
    baseline.name = "without-momentum-management"
    baseline.scenario.config.pop("momentum_management")
    rejected = GdsScheduler().plan(baseline)
    saturation = [v for v in rejected.violations if v.code == "WHEEL_SATURATION"]
    assert rejected.status != "FEASIBLE" and saturation
    assert not any(v.code == "WHEEL_INITIAL_LIMIT" for v in rejected.violations)
    project = MissionProject(name="automatic-momentum")
    project.add_item(source)
    project.add_item(rejected)
    planner = MissionPlanner(project)
    automatic = planner.evaluate(source)
    assert automatic.feasible and automatic.twin.success
    dump = next(a for a in automatic.schedule.actions if a.kind == "momentum_dump")
    stabilization = next(a for a in automatic.schedule.actions if a.kind == "stabilize_after_dump")
    assert dump.start_s < min(v.time_range[0] for v in saturation)
    assert dump.duration_s == 20. and stabilization.duration_s > 70.
    assert automatic.science.metrics["science_completion"] == 1.
    receipt = {"baseline_status": rejected.status, "first_saturation_s": min(v.time_range[0] for v in saturation),
        "initial_wheel_momenta_nms": [.8955, .2985, -.8955, -.2985], "wheel_limit_nms": .9,
        "automatic_status": automatic.schedule.status, "native_success": automatic.twin.success,
        "actions": [a.to_dict() for a in automatic.schedule.actions],
        "momentum_search": automatic.schedule.diagnostics["momentum_search"],
        "momentum_dumps": automatic.twin.final_state["momentum_dumps"],
        "science_metrics": automatic.science.metrics, "soap_result": automatic.twin.provenance["soap_result"]}
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(receipt, ensure_ascii=False, indent=2))

    high_margin = source.clone()
    high_margin.name = "early-dump-tradeoff"
    high_margin.scenario.config["wheel_momentum_limits_nms"] = [149.9664]*4
    high_margin.scenario.config["objectives"] = [
        {"name": "fuel_remaining", "source": "telemetry", "metric": "propellant_kg", "reduction": "min", "direction": "max", "unit": "kg"},
        {"name": "wheel_1_margin", "source": "telemetry", "metric": "wheel_1_margin_nms", "reduction": "min", "direction": "max", "unit": "N m s"}]
    project.add_item(high_margin)
    variables = [{"kind": "decision", "path": ["dump_start_indices", 0], "type": "int", "bounds": [-1, 1]}]
    codec = DecisionCodec(high_margin, variables)
    no_early = planner.evaluate(codec.decode([-1.]))
    early = planner.evaluate(codec.decode([1.]))
    assert no_early.feasible and early.feasible
    assert not any(a.kind == "momentum_dump" for a in no_early.schedule.actions)
    assert len([a for a in early.schedule.actions if a.kind == "momentum_dump"]) == 1
    assert early.schedule.diagnostics["momentum_search"]["trigger"] == "outer_request"
    assert codec.repaired([1.], early).tolist() == [1.]
    assert no_early.objectives["fuel_remaining"] > early.objectives["fuel_remaining"]
    assert early.objectives["wheel_1_margin"] > no_early.objectives["wheel_1_margin"]
    directory = output.with_suffix("").with_name(output.stem + "-outer")
    optimized = OuterOptimizer().optimize(high_margin, variables, planner.evaluate, directory, generations=2, population=6)
    assert optimized["front"]
    receipt.update(early_choice={"without_dump": no_early.objectives, "with_dump": early.objectives,
        "repaired_decisions": early.schedule.repaired_decisions}, outer=optimized,
        applicability=["synthetic 140 s, native solar-pressure torque, artificial 0.9 N m s limit",
            "multiple dumps verified separately by protocol tests; not a multiday mission acceptance",
            "L4 is Single Dish exposure completion proxy, not SNR or Fisher information",
            "Pareto uses measured fuel and wheel-1 margin; no normalized safety score"])
    bundle = export_example(output, [source, rejected, automatic.schedule, automatic.twin, automatic.science,
                                    automatic, high_margin, no_early, early])
    receipt["portable_bundle"] = str(bundle)
    output.write_text(json.dumps(receipt, ensure_ascii=False, indent=2))
    print(json.dumps({"status": automatic.schedule.status, "dump_start_s": dump.start_s,
        "stabilization_s": stabilization.duration_s, "first_saturation_s": receipt["first_saturation_s"],
        "early_tradeoff": receipt["early_choice"], "outer_front_count": len(optimized["front"])}, ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("build/certification/automatic-momentum-native.json"))
    main(parser.parse_args().output)
