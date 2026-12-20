"""MSB только antennaarray: каталог, кандидаты, события и локальный поиск; без SOAP."""

from planner.domain import MissionProject
from planner.domain import (
    DataProduct,
    ExperimentIntent,
    MissionAllocation,
    OptimizationResult,
    PlanEvaluation,
    ScheduleCandidate,
)
from planner.errors import PlannerError
from planner.physics.astrometry.icrf3 import ICRF3_SX_URL, parse_icrf3_sx
from planner.operations.workflow import optimize_repaired_plans
from planner.ports.operation import object_schema
from planner.ports.tasks import project_task
from planner.plugins.scheduler.window import event_search
from planner.plugins.scheduler.antenna.antenna_candidates import candidate_intent, propose_scan_intents
from planner.plugins.science.data_products import ICRF3, table_product
from planner.storage.local_project_store import safe_path


@project_task("import_icrf3", (ExperimentIntent, MissionProject), (DataProduct,),
    parameters_schema=object_schema({'file_path': {'type': 'string'}, 'max_sources': {'type': 'integer'}},
        required=('file_path',), error_code='0198_CATALOGUE_INPUT_REQUIRED'))
def ImportIcrf3(context, obj, attributes):
    """Импортировать загруженный ICRF3 S/X в неизменяемый каталог проекта."""
    # Выбранная задача определяет вариант; файл берётся из files текущего проекта.
    if isinstance(obj, ExperimentIntent) and obj.snapshot.domain != "antennaarray":
        raise PlannerError('2203_ANTENNA_MODEL_INVALID', "Импорт предназначен для антенной задачи")
    store, project_id = context.planner.artifact_store, context.planner.project.name
    if store is None:
        raise PlannerError("CATALOGUE_INPUT_REQUIRED", "Укажите file_path внутри files проекта и ProjectStore")
    path = safe_path(store.project_path(project_id) / "files", attributes["file_path"])
    if path.stat().st_size > 8_000_000:
        raise PlannerError("ICRF3_INPUT_INVALID", "Файл ICRF3 превышает 8 MB")
    data = path.read_bytes()
    sources = parse_icrf3_sx(data, max_sources=attributes.get("max_sources", 10000))
    artifact = store.put_artifact(project_id, data, role="icrf3-sx", media_type="text/plain")
    return context.keep(table_product(ICRF3, name="icrf3-sx", artifact=artifact, sources=sources,
        provenance={"source_url": ICRF3_SX_URL, "format": "IERS ICRF3 S/X", "source_sha256": artifact.sha256}))


@project_task("generate_antenna_candidates", (ExperimentIntent,), (ExperimentIntent,),
    parameters_schema=object_schema({'catalogue_name': {'type': 'string'}, 'scan_intents': {'type': 'array'},
        'proposal': {'type': 'object'}}, required=('catalogue_name',), error_code='0045_ANTENNA_CANDIDATES_INVALID') | {
            'oneOf': [{'required': ['scan_intents']}, {'required': ['proposal']}]})
def GenerateAntennaCandidates(context, obj, attributes):
    """Сохранить новую задачу из явных ScanIntent либо воспроизводимых предложений."""
    # catalogue_name обязателен; ровно один из scan_intents/proposal.
    catalogue = context.planner.materialize(context.planner.project.get_item(attributes["catalogue_name"]))
    if obj.snapshot.domain != "antennaarray":
        raise PlannerError('2203_ANTENNA_MODEL_INVALID', "Генерация предназначена для антенной сети")
    proposal = attributes.get("proposal")
    requests = attributes.get("scan_intents")
    if proposal is not None:
        try:
            requests = propose_scan_intents(obj.snapshot, **proposal)
        except TypeError as error:
            raise PlannerError("ANTENNA_CANDIDATES_INVALID", "Проверьте поля proposal по документации") from error
    return context.keep(candidate_intent(context.planner.materialize(obj), catalogue, requests, proposal=proposal))


@project_task("allocate_antenna_windows", (ExperimentIntent,), (MissionAllocation,),
    parameters_schema=object_schema({'windows': {'type': ['array', 'null']},
        'window_duration_s': {'type': ['number', 'null']}, 'max_windows': {'type': 'integer'}}))
def AllocateAntennaWindows(context, obj, attributes):
    """Сохранить календарные окна антенной задачи до L2/L3 уточнения."""
    # Далее refine_mission уточняет одно окно и сохраняет MissionProgress.
    from planner.plugins.outer.antenna.antenna import allocate_antenna
    return context.keep(allocate_antenna(context.planner.materialize(obj), **attributes))


@project_task("apply_antenna_event", (ScheduleCandidate,), (ScheduleCandidate,),
    publication_types=(PlanEvaluation, OptimizationResult),
    parameters_schema=object_schema({'event': {'type': 'object'}, 'window_s': {'type': 'array'},
        'goal_ids': {'type': ['array', 'null']}, 'release_future_locks': {'type': 'boolean'},
        'pareto': {'type': ['object', 'null']}}, required=('event',)))
def ApplyAntennaEvent(context, obj, attributes):
    """Сохранить событие, историю и новое продолжение антенного плана."""
    from planner.runtime.engines.scheduling import scheduler_binding
    from planner.plugins.scheduler.antenna.antenna_events import prepare_antenna_event, repair_antenna_event
    draft, receipt = prepare_antenna_event(context.planner.materialize(obj), attributes["event"],
                                          release_future_locks=attributes.get("release_future_locks", False))
    context.keep(draft)
    scheduler, twin, _ = scheduler_binding(context.planner.registry, draft.snapshot)
    result = repair_antenna_event(draft, receipt, scheduler, twin=twin,
                                  window_s=attributes.get('window_s'), goal_ids=attributes.get('goal_ids'))
    receipt = result.diagnostics["antenna_event"]
    options = attributes.get("pareto")
    intent = event_search(context, draft, receipt, options, name="antenna-event-search",
        trigger="infeasible", needed=result.status != "FEASIBLE", error_code="0051_ANTENNA_EVENT_PARETO_INVALID",
        kinds=("preferred_start", "duration", "source_choice", "station_subset_choice"))
    if intent is not None:
        for variable in options["variables"]:
            if variable["kind"] == "duration":
                lower, upper = draft.snapshot.config["scan_duration_range_s"]
                if not lower <= variable["bounds"][0] < variable["bounds"][1] <= upper:
                    raise PlannerError("ANTENNA_EVENT_PARETO_INVALID", "Экспозиции должны лежать в разрешённом диапазоне scan")

        def repair(candidate):
            local = draft.clone()
            local.goals, local.repaired_decisions = candidate.goals.clone(), candidate.decisions
            # Старые свободные placements — лишь начальное приближение GDS.
            # Фактические source/resources/duration декодируются из новых goals.
            try:
                return repair_antenna_event(local, receipt, scheduler, window_s=receipt["window_s"], goal_ids=receipt["goal_ids"])
            except PlannerError as error:
                if error.code != "0478_GOAL_WINDOW_EMPTY":
                    raise
                from planner.domain import Violation
                local.set({"status": "INFEASIBLE", "checked_hash": None,
                           "violations": [Violation(name="event-window", code=error.code, message=error.message)]})
                return local

        optimized = optimize_repaired_plans(context, intent, options, repair, directory="antenna-event-pareto")
        receipt.update(pareto_status="computed", optimization_ref=optimized.name)
    return context.keep(result)


TASKS = (ImportIcrf3, GenerateAntennaCandidates, AllocateAntennaWindows, ApplyAntennaEvent)
