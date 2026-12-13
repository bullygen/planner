"""КРСДБ: GDS, SOAP, обслуживание и зависимости калибровки.

Синтетический приёмник/массив/источник: проверка исполнения цепочки,
не научная приёмка трёх суток M87*. Калибратор учебный, совпадает с target.
По умолчанию L4 выключен. Для видностей передайте --intent с явно
настроенными visibility/image и полной внешней ARIADNA.
"""

# Начальное состояние и механика радиотелескопа взяты из общей учебной модели SOAP.
from planner.errors import PlannerError
from planner.presets.spacecraft import build_spacecraft_input, resource_inputs, soap_configuration

from planner.presets.interferometry import interferometer_session

from planner.plugins.scheduler.spacecraft.calibrated_scans import observation_sequence

from planner.domain.simulation import native_result_view
import argparse
import json
from pathlib import Path
from planner import MissionPlanner
from planner.domain import ExperimentIntent, MissionProject
from planner.domain.plans import require_checked
from planner.operations.workflow import configured_science
from planner.plugins.scheduler.spacecraft.observation_sequence import execution_dependencies
from planner.storage.local_project_store import digest


def build_interferometry_input(*, seed=42, scan_count=6, service_s=2.0):
    """Три наземные станции и бортовой GP3. Чувствительность, небо и точность калибровки учебные."""
    # Калибратор и учебный источник находятся в одном направлении.
    return interferometer_session(
        band="GP3",
        sample_rate_hz=4e9,
        calibrator_offset_deg=0.,
        scan_duration_s=10.,
        service_s=service_s,
        scan_count=scan_count,
        seed=seed,
    )


def main(output, *, intent=None):
    """Проверить цепочку и удаление обслуживания одной калибровки из маски.

    Без intent используются шесть сканов, две калибровки и service по 1 s.
    Переданный intent копируется; научные поля не добавляются автоматически.
    Возвращается сохранённый словарь результатов.
    """
    output = Path(output)
    intent = build_interferometry_input(scan_count=6, service_s=1.0) if intent is None else intent.clone()
    if not any((g.kind == "calibration_scan" for g in intent.goals.get_items())):
        raise PlannerError("EXAMPLE_CALIBRATION_REQUIRED", "Пример требует пачку с калибровкой полной тройки")
    project = MissionProject(name="svlbi-service-chain")
    project.add_item(intent)
    planner = MissionPlanner(project)
    observer, _ = configured_science(planner.registry, intent.scenario)
    if observer is not None and intent.scenario.profile.observation != "visibility":
        raise PlannerError("EXAMPLE_VISIBILITY_REQUIRED", "Научная ветвь примера требует observation=visibility")
    schedule = planner.schedule(intent)
    output.parent.mkdir(parents=True, exist_ok=True)
    receipt = {
        "status": schedule.status,
        "violations": [v.to_dict() for v in schedule.violations],
        "intent_hash": digest(intent.to_dict()),
        "schedule_hash": schedule.checked_hash,
    }
    output.write_text(json.dumps(receipt, indent=2, ensure_ascii=False))
    require_checked(schedule)
    execution = planner.simulate(schedule)
    receipt.update(
        native_success=execution.success,
        soap_result=native_result_view(execution.provenance["soap_result"]),
        execution_violations=[v.to_dict() for v in execution.feedback.violations],
    )
    output.write_text(json.dumps(receipt, indent=2, ensure_ascii=False))
    assert execution.success, receipt["execution_violations"]
    services = [a for a in execution.executed_actions if a.kind == "service_scan"]
    assert len(services) == sum((g.kind == "service_scan" for g in intent.goals.get_items()))
    calibration = next((a for a in execution.executed_actions if a.kind == "calibration_scan"))
    changed = execution.clone()
    failed = next((a for a in services if a.goal_id == calibration.parameters["service_goal_id"]))
    changed.executed_actions = [a for a in changed.executed_actions if a.name != failed.name]
    changed.success = False
    affected = set(calibration.parameters["calibrates_goal_ids"])
    usable, dependency_errors = execution_dependencies(schedule, changed.executed_actions)
    assert not affected.intersection((a.goal_id for a in usable))
    unaffected = {a.goal_id for a in execution.executed_actions if a.kind == "science_scan"} - affected
    assert unaffected <= {a.goal_id for a in usable}
    science, nominal, partial_count = (None, None, None)
    if observer is not None:
        data = planner.synthesize(execution)
        science = planner.infer(data)
        partial = observer.generate(changed)
        affected_names = {a.name for a in schedule.actions if a.goal_id in affected}
        assert not affected_names.intersection((r["scan_id"] for r in partial.records))
        nominal, partial_count = (len(data.records), len(partial.records))
    durations = {a.duration_s for a in services}
    receipt.update(
        service_count=len(services),
        service_duration_s=next(iter(durations)) if len(durations) == 1 else None,
        science=science.metrics if science is not None else None,
        science_enabled=observer is not None,
        nominal_visibilities=nominal,
        missing_calibration_service_visibilities=partial_count,
        usable_science_after_mask=sum((a.kind == "science_scan" for a in usable)),
        dependency_violations=[v.to_dict() for v in dependency_errors],
        fault_injection={
            "kind": "post_execution_mask_removal",
            "action": failed.name,
            "native_fault_dynamics_simulated": False,
        },
        applicability=[
            "real native SOAP/GDS with explicit service durations",
            "physical inputs are taken from the supplied intent; defaults are synthetic",
            "mask removal tests execution dependencies, not hardware fault dynamics",
            "short session; not 2-3 day or flight acceptance",
        ],
        resources=execution.final_state["resources"],
        msb_journal_entries=len(planner.journal.entries),
    )
    output.with_suffix(".project.json").write_text(json.dumps(project.to_dict(), ensure_ascii=False))
    output.write_text(json.dumps(receipt, indent=2, ensure_ascii=False))
    print(
        json.dumps(
            {
                k: receipt[k]
                for k in (
                    "status",
                    "native_success",
                    "service_count",
                    "nominal_visibilities",
                    "missing_calibration_service_visibilities",
                    "science",
                )
            },
            ensure_ascii=False,
        )
    )
    return receipt


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("build/certification/svlbi-service-chain.json"))
    parser.add_argument("--intent", type=Path, help="Явный вход, включая научный профиль при необходимости")
    args = parser.parse_args()
    main(
        args.output,
        intent=ExperimentIntent.from_dict(json.loads(args.intent.read_text())) if args.intent else None,
    )
