"""КРСДБ: каталог → настоящее перенаведение → сканы и зависимости калибровки.

Все источники, измерения каталога и SEFD синтетические. Измеренная длительность
разворота получена SOAP; точность переноса фаз/амплитуд этот пример не измеряет.
По умолчанию наука выключена. --intent позволяет передать свою задачу;
для видностей нужны явные visibility/image и полная внешняя ARIADNA.
"""

import argparse
import json
from pathlib import Path

from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import ExperimentIntent, MissionProject
from mission_planner.domain.plans import require_checked
from mission_planner.operations.workflow import configured_science
from mission_planner.scenarios.svlbi import catalogue_demo_intent
from mission_planner.scenarios.svlbi_sequence import execution_dependencies
from mission_planner.storage.local_project_store import ProjectStore, digest
from mission_planner.storage.payloads import externalize


def main(output, *, intent=None):
    """Сохранить выбор, исполнение и переносимый проект; L4 подключается явно.

    Неудачный поиск также оставляет receipt. Входной intent не изменяется.
    Возвращается словарь результатов после успешного исполнения.
    """
    output = Path(output)
    intent = catalogue_demo_intent() if intent is None else intent.clone()
    if not intent.scenario.config.get('svlbi_calibration'):
        raise ValueError('Пример требует каталог и контракты калибраторов')
    project = MissionProject(name="svlbi-calibrator-selection")
    project.add_item(intent)
    planner = MissionPlanner(project)
    observer, _ = configured_science(planner.registry, intent.scenario)
    if observer is not None and intent.scenario.profile.observation != 'visibility':
        raise ValueError('Научная ветвь примера требует observation=visibility')
    schedule = planner.schedule(intent)
    receipt = {"status": schedule.status, "violations": [v.to_dict() for v in schedule.violations],
        "selection": schedule.diagnostics.get("svlbi_calibration_selection"), "intent_hash": digest(intent.to_dict())}
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(receipt, ensure_ascii=False, indent=2))
    require_checked(schedule)
    selected = next(a for a in schedule.actions if a.kind == "calibration_scan")
    trials = receipt["selection"]["attempts"]
    feasible = [row for row in trials if row['status'] == 'FEASIBLE']
    best = min(feasible, key=lambda row: row['slew_s'])
    assert best['selected'][selected.goal_id] == selected.target_id
    execution = planner.simulate(schedule)
    receipt.update(native_success=execution.success, soap_result=execution.provenance['soap_result'],
                   execution_violations=[v.to_dict() for v in execution.feedback.violations])
    output.write_text(json.dumps(receipt, ensure_ascii=False, indent=2))
    assert execution.success, [v.to_dict() for v in execution.feedback.violations]
    altered = execution.clone()
    altered.executed_actions = [a for a in altered.executed_actions if a.goal_id != selected.goal_id]
    altered.success = False
    affected = set(selected.parameters['calibrates_goal_ids'])
    usable, dependency_errors = execution_dependencies(schedule, altered.executed_actions)
    assert not affected.intersection(a.goal_id for a in usable)
    dataset, science, partial_count = None, None, None
    if observer is not None:
        dataset = planner.synthesize(execution)
        science = planner.infer(dataset)
        partial = observer.generate(altered)
        affected_names = {a.name for a in schedule.actions if a.goal_id in affected}
        assert not affected_names.intersection(row['scan_id'] for row in partial.records)
        partial_count = len(partial.records)
    receipt.update(native_success=execution.success, soap_result=execution.provenance["soap_result"],
        schedule_hash=schedule.checked_hash, actions=[a.to_dict() for a in schedule.actions],
        selected_evidence=schedule.diagnostics["svlbi_calibration_evidence"],
        science_enabled=observer is not None,
        nominal_visibilities=len(dataset.records) if dataset is not None else None,
        missing_calibration_visibilities=partial_count,
        science_metrics=science.metrics if science is not None else None,
        usable_science_after_mask=sum(a.kind == 'science_scan' for a in usable),
        dependency_violations=[v.to_dict() for v in dependency_errors],
        msb_journal_entries=len(planner.journal.entries),
        applicability=["genuine GDS/SOAP; search scope is recorded in selection attempts",
            "station availability and visibility checked for each selected calibration and its triplet",
            "physical inputs are taken from the supplied intent; defaults are synthetic",
            "post-execution calibration mask removal, not hardware fault dynamics",
            "not multiday or flight/scientific acceptance"])
    store = ProjectStore(output.with_suffix(".store"))
    project_id = "svlbi-calibrators"
    if not store.project_path(project_id).exists():
        store.create(project_id, "Выбор калибратора КРСДБ")
    bundle_project = MissionProject(name=project_id)
    bundle_project.create_item()
    bundle_project.get_item("metadata").title = "Выбор калибратора КРСДБ"
    for item in (intent, schedule, execution, dataset, science):
        if item is not None:
            bundle_project.add_item(externalize(item, store, project_id))
    store.save(project_id, bundle_project)
    bundle = output.with_suffix(".tar.gz")
    store.export_bundle(project_id, bundle)
    receipt["portable_bundle"] = str(bundle)
    output.write_text(json.dumps(receipt, ensure_ascii=False, indent=2))
    print(json.dumps({k: receipt[k] for k in ("status", "native_success", "selection", "nominal_visibilities", "science_metrics")}, ensure_ascii=False))
    return receipt


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("build/certification/svlbi-calibrator-selection.json"))
    parser.add_argument('--intent', type=Path, help='Явный вход, включая научный профиль при необходимости')
    args = parser.parse_args()
    main(args.output, intent=ExperimentIntent.from_dict(json.loads(args.intent.read_text())) if args.intent else None)
