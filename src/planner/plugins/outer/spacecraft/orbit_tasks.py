"""MSB КРСДБ: поиск эпохи, новая задача, сравнение исполненных L2–L4 вариантов."""

from planner.domain import CandidateSearchResult, ExperimentIntent, OptimizationResult
from planner.errors import PlannerError
from planner.ports.schema import finite_number
from planner.runtime.runs.cache import EvaluationCache
from planner.ports.operation import object_schema
from planner.ports.tasks import project_task
from planner.plugins.outer.spacecraft.orbit_windows import materialize_window, search_windows
from planner.storage.local_project_store import digest


CANDIDATE_VIEW = {
    "title": "Орбитальные окна",
    "instruction": "Выберите окно, затем создайте для него задачу.",
    "columns": [{"label": "Индекс", "path": "candidate_index"},
                {"label": "Начало UTC", "path": "epoch_utc"},
                {"label": "Средняя проекция, м", "path": "mean_projected_baseline_m"}],
    "selection": {"task": "materialize_orbit_window", "attributes": {
        "candidate_index": {"row": "candidate_index"},
        "soap_step_s": {"object": "intent.snapshot.config.soap_payload.simulation.step"}}},
}


@project_task("search_orbit_windows", ('experimentintent',), (CandidateSearchResult,),
    parameters_schema=object_schema({
        **{key: {'type': 'string'} for key in ('orbit_path', 'search_start_utc', 'search_end_utc')},
        **{key: {'type': 'number'} for key in ('max_mean_projection_m', 'search_step_s', 'max_gap_s')},
        'max_search_samples': {'type': 'integer'}, 'source_id': {'type': ['string', 'null']}},
        required=('orbit_path', 'search_start_utc', 'search_end_utc', 'max_mean_projection_m', 'search_step_s', 'max_gap_s'),
        error_code='0838_ORBIT_SEARCH_INVALID'),
    result_formats=('orbit-windows-1.0',))
def SearchOrbitWindows(context, obj, attributes):
    """Геометрический поиск по загруженной OEM; без обращения к SOAP."""
    # orbit_path относителен files проекта; длина окна равна горизонту задачи.
    return context.keep(search_windows(context.planner.materialize(obj), context.planner.artifact_store,
                                    context.planner.project.name, **attributes))


@project_task("materialize_orbit_window", ('candidatesearchresult',), (ExperimentIntent,),
    parameters_schema=object_schema({'candidate_index': {'type': 'integer'}, 'soap_step_s': {'type': 'number'},
        'max_rows': {'type': 'integer'}}, required=('candidate_index', 'soap_step_s'), error_code='0822_ORBIT_CANDIDATE_INVALID'),
    input_formats={"candidatesearchresult": ("orbit-windows-1.0",)})
def MaterializeOrbitWindow(context, obj, attributes):
    """Создать задачу для одного геометрического кандидата и подготовить таблицу SOAP."""
    # candidate_index и soap_step_s задаются явно; max_rows ограничивает размер OEM.
    return context.keep(materialize_window(context.planner.materialize(obj), context.planner.artifact_store,
                                        context.planner.project.name, **attributes))


@project_task("compare_orbit_windows", ('candidatesearchresult',), (OptimizationResult,),
    parameters_schema=object_schema({'candidate_indices': {'type': 'array', 'minItems': 1, 'uniqueItems': True,
        'items': {'type': 'integer', 'minimum': 0}}, 'soap_step_s': {'type': 'number'},
        'max_rows': {'type': 'integer'}, 'repair_limit': {'type': 'integer', 'minimum': 0, 'maximum': 100}},
        required=('candidate_indices', 'soap_step_s'), error_code='0822_ORBIT_CANDIDATE_INVALID'),
    input_formats={"candidatesearchresult": ("orbit-windows-1.0",)})
def CompareOrbitWindows(context, obj, attributes):
    """Серверный L1: оценить заданные окна через штатный L2–L4 и выделить Pareto front."""
    # Никакого physics proxy: infeasible окна исключаются, оценки кэшируются для resume.
    if context.planner.run_directory is None:
        raise PlannerError("RUN_CONTEXT_REQUIRED", "Сравнение требует durable run directory")
    obj = context.planner.materialize(obj)
    indices = attributes["candidate_indices"]
    if any(type(i) is not int or i >= len(obj.candidates) for i in indices):
        raise PlannerError("ORBIT_CANDIDATE_INVALID", "Нужны целые индексы из сохранённого списка окон")
    from planner.domain.mission.objectives import objective_units
    if not objective_units(obj.intent.snapshot):
        raise PlannerError("OBJECTIVE_INVALID", "Задайте отдельные цели и направления min/max")
    specs = obj.intent.snapshot.config["objectives"]
    from planner.runtime.engines.dependencies import require_module
    require_module('pymoo.util.nds.non_dominated_sorting', extra='models')
    from planner.plugins.outer.optimization.nsga import _measured_front
    identity = digest({"search": obj.to_dict(), "parameters": attributes})
    cache = EvaluationCache(context.planner.run_directory / "orbit-windows" / identity,
                            versions=context.planner.engine_context.software_manifest(),
                            input_provider=context.planner.engine_context.evaluation_inputs)
    records, feasible = [], []
    for index in indices:
        if context.planner.control:
            context.planner.control()
        intent = context.planner.run_task(obj, candidate_index=index,
            soap_step_s=attributes["soap_step_s"], max_rows=attributes.get("max_rows", 2_000_000), task='materialize_orbit_window')
        evaluation, key = cache.evaluate(intent, lambda candidate: context.planner.evaluate(
            candidate, repair_limit=attributes.get("repair_limit", 3)))
        # Worker мог остановиться после записи cache до commit проекта.
        # Восстанавливаем именованные результаты, чтобы UI ссылки оставались рабочими.
        for entity in (evaluation.schedule, evaluation):
            if entity.name not in {item.name for item in context.planner.project.get_items()}:
                context.planner.project.add_item(entity)
        if evaluation.feasible and ((evaluation.science is None and any(s['source'] == 'science' for s in specs)) or any(
                not finite_number(evaluation.objectives.get(s["name"])) for s in specs)):
            raise PlannerError("OBJECTIVE_UNAVAILABLE", "Допустимое окно требует конечных выбранных критериев и запрошенного L4")
        record = {"candidate_index": index, "epoch_utc": intent.snapshot.epoch_utc,
            "intent": intent.name, "evaluation": evaluation.name, "cache_key": key,
            "schedule": evaluation.schedule.name, "feasible": evaluation.feasible,
            "objectives": evaluation.objectives}
        records.append(record)
        if evaluation.feasible:
            feasible.append(record)
        if context.planner.progress:
            context.planner.progress({"completed_windows": len(records), "window_count": len(indices)})
    front = _measured_front(feasible, specs)
    return context.keep(OptimizationResult(name="orbit-comparison", mode="pareto", results={
        "front": front, "records": records, "feasible_count": len(feasible), "evaluation_count": len(records),
        "engine": "L2-L4 explicit orbit window comparison", "identity": identity, "objectives": specs,
        "unexamined_candidates": sorted(set(range(len(obj.candidates))) - set(indices)),
        "scope": "specified windows and supplied within-session decisions; not a global optimum"}))


TASKS = (SearchOrbitWindows, MaterializeOrbitWindow, CompareOrbitWindows)
