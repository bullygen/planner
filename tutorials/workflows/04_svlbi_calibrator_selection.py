"""КРСДБ: каталог, настоящее перенаведение, сканы и зависимости калибровки.

Все источники, измерения каталога и SEFD синтетические. Измеренная длительность
разворота получена SOAP; точность переноса фаз/амплитуд этот пример не измеряет.
По умолчанию наука выключена. --intent позволяет передать свою задачу;
для видностей нужны явные visibility/image и полная внешняя ARIADNA.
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
from planner.storage.local_project_store import ProjectStore, digest
from planner.storage.payloads import externalize


def build_calibration_input(*, seed=42):
    """КРСДБ: синтетические измерения, два отдельных калибратора и отвергнутый третий.

    Короткая интеграционная задача; не каталог ALMA и не параметры реальных AGN.
    GDS размещает науку, калибровки и обслуживание с учётом времени поворота.
    """
    import math
    from copy import deepcopy
    from planner.plugins.science.data_products import calibration_catalogue

    intent = build_interferometry_input(seed=seed, scan_count=3)
    scenario, horizon = (intent.scenario, 180.0)
    scenario.horizon_s = horizon
    for station in scenario.config["stations"]:
        station["availability"] = [[0.0, horizon]]
    scenario.config["soap_payload"]["simulation"]["interval"] = horizon
    scenario.config["resources"] = resource_inputs(horizon)
    scenario.config["orientation"]["reference_axis_body"] = [0.0, 0.0, 1.0]
    source = scenario.config["sources"][0]
    scenario.config["sources"] = [source]
    sources, contracts = ([], {})
    for sid, offset, variability in (
        ("synthetic-near", 0.001, 0.01),
        ("synthetic-far", 0.003, 0.02),
        ("synthetic-variable", 0.0001, 0.5),
    ):
        calibrator = dict(
            deepcopy(source),
            source_id=sid,
            ra_rad=(source["ra_rad"] + offset) % (2 * math.pi),
            roles=["phase"],
            priority=1.0,
            measurements={
                "GP3": {
                    "epoch_utc": scenario.epoch_utc,
                    "evidence_ref": "synthetic integration fixture; no measured sky source",
                    "flux_jy": 2.0,
                    "compact_fraction": 0.95,
                    "fractional_variability": variability,
                }
            },
        )
        sources.append(calibrator)
    calibration = next((g for g in intent.goals.get_items() if g.kind == "calibration_scan"))
    service = intent.goals.get(calibration.parameters["service_goal_id"])
    request = {
        "role": "phase",
        "bands": ["GP3"],
        "max_separation_deg": 1.0,
        "minimum_flux_jy": {"GP3": 1.0},
        "minimum_compactness": 0.8,
        "max_fractional_variability": 0.1,
        "max_measurement_age_days": 30.0,
        "required_station_ids": [s["station_id"] for s in scenario.config["stations"]],
    }
    calibration.parameters["calibration_request"] = request
    for candidate in sources:
        contracts[candidate["source_id"]] = {
            "duration_s": 10.0,
            "roll_rad": 0.0,
            "pointing_tolerance_rad": 0.0001,
            "additional_power_w": 20.0,
            "bands": ["GP3"],
            "recording_streams": deepcopy(calibration.parameters["recording_streams"]),
            "provenance": {"synthetic": True},
        }
    scenario.config["svlbi_calibration"] = {
        "catalogue": calibration_catalogue(name="synthetic-svlbi-calibrators", sources=sources).to_dict(),
        "contracts": contracts,
        "selection_order": ["slew_s"],
        "max_combinations": 4,
    }
    # Собственная программа: калибруем только первые два наблюдения.
    # Третье независимо от этой калибровки; подготовку калибратора здесь
    # не запрашиваем. Нужный разворот всё равно рассчитывается SOAP.
    from planner.domain import Goals

    observations = [g for g in intent.goals.get_items() if g.kind == "science_scan"]
    calibration.parameters["calibrates_goal_ids"] = [g.name for g in observations[:2]]
    for goal in observations[2:]:
        goal.parameters.pop("calibration_goal_id", None)
    calibration.parameters.pop("service_goal_id")
    selected_goals = Goals(name="my-observation-program")
    for goal in intent.goals.get_items():
        if goal.name != service.name:
            selected_goals.add(goal)
    intent.goals = selected_goals
    scenario.config["constraints"] = [rule for rule in scenario.config["constraints"]
        if service.name not in (rule["expression"]["before"], rule["expression"]["after"])]
    intent.name = "svlbi-catalogue-demo"
    return intent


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
    """Сохранить выбор, исполнение и переносимый проект; L4 подключается явно.

    Неудачный поиск также оставляет receipt. Входной intent не изменяется.
    Возвращается словарь результатов после успешного исполнения.
    """
    output = Path(output)
    # Для каждого кандидата достаточно допустимого плана. Ниже сравниваем
    # время, которое заняли подтверждённые в SOAP манёвры с успокоением.
    search_method = "greedy" if intent is None else "auto"
    intent = build_calibration_input() if intent is None else intent.clone()
    if not intent.scenario.config.get("svlbi_calibration"):
        raise PlannerError("EXAMPLE_CALIBRATOR_CATALOGUE", "Пример требует каталог и контракты калибраторов")
    project = MissionProject(name="svlbi-calibrator-selection")
    project.add_item(intent)
    planner = MissionPlanner(project)
    observer, _ = configured_science(planner.registry, intent.scenario)
    if observer is not None and intent.scenario.profile.observation != "visibility":
        raise PlannerError("EXAMPLE_VISIBILITY_REQUIRED", "Научная ветвь примера требует observation=visibility")
    schedule = planner.schedule(intent, solver_method=search_method)
    receipt = {
        "status": schedule.status,
        "violations": [v.to_dict() for v in schedule.violations],
        "selection": schedule.diagnostics.get("svlbi_calibration_selection"),
        "intent_hash": digest(intent.to_dict()),
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(receipt, ensure_ascii=False, indent=2))
    require_checked(schedule)
    selected = next((a for a in schedule.actions if a.kind == "calibration_scan"))
    trials = receipt["selection"]["attempts"]
    feasible = [row for row in trials if row["status"] == "FEASIBLE"]
    best = min(feasible, key=lambda row: row["slew_s"])
    assert best["selected"][selected.goal_id] == selected.target_id
    execution = planner.simulate(schedule)
    receipt.update(
        native_success=execution.success,
        soap_result=native_result_view(execution.provenance["soap_result"]),
        execution_violations=[v.to_dict() for v in execution.feedback.violations],
    )
    output.write_text(json.dumps(receipt, ensure_ascii=False, indent=2))
    assert execution.success, [v.to_dict() for v in execution.feedback.violations]
    altered = execution.clone()
    altered.executed_actions = [a for a in altered.executed_actions if a.goal_id != selected.goal_id]
    altered.success = False
    affected = set(selected.parameters["calibrates_goal_ids"])
    usable, dependency_errors = execution_dependencies(schedule, altered.executed_actions)
    assert not affected.intersection((a.goal_id for a in usable))
    dataset, science, partial_count = (None, None, None)
    if observer is not None:
        dataset = planner.synthesize(execution)
        science = planner.infer(dataset)
        partial = observer.generate(altered)
        affected_names = {a.name for a in schedule.actions if a.goal_id in affected}
        assert not affected_names.intersection((row["scan_id"] for row in partial.records))
        partial_count = len(partial.records)
    receipt.update(
        native_success=execution.success,
        soap_result=native_result_view(execution.provenance["soap_result"]),
        schedule_hash=schedule.checked_hash,
        actions=[a.to_dict() for a in schedule.actions],
        selected_evidence=schedule.diagnostics["svlbi_calibration_evidence"],
        science_enabled=observer is not None,
        nominal_visibilities=len(dataset.records) if dataset is not None else None,
        missing_calibration_visibilities=partial_count,
        science_metrics=science.metrics if science is not None else None,
        usable_science_after_mask=sum((a.kind == "science_scan" for a in usable)),
        dependency_violations=[v.to_dict() for v in dependency_errors],
        msb_journal_entries=len(planner.journal.entries),
        applicability=[
            "genuine GDS/SOAP; search scope is recorded in selection attempts",
            "station availability and visibility checked for each explicitly linked observation",
            "physical inputs are taken from the supplied intent; defaults are synthetic",
            "post-execution calibration mask removal, not hardware fault dynamics",
            "not multiday or flight/scientific acceptance",
        ],
    )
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
    print(
        json.dumps(
            {
                k: receipt[k]
                for k in ("status", "native_success", "selection", "nominal_visibilities", "science_metrics")
            },
            ensure_ascii=False,
        )
    )
    return receipt


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output", type=Path, default=Path("build/certification/svlbi-calibrator-selection.json")
    )
    parser.add_argument("--intent", type=Path, help="Явный вход, включая научный профиль при необходимости")
    args = parser.parse_args()
    main(
        args.output,
        intent=ExperimentIntent.from_dict(json.loads(args.intent.read_text())) if args.intent else None,
    )
