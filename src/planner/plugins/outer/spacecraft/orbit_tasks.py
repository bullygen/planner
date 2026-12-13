"""MSB КРСДБ: поиск эпохи, новая задача, сравнение исполненных L2–L4 вариантов."""

import math
from typing import ClassVar

import numpy as np

from planner.domain import CandidateSearchResult, ExperimentIntent, OptimizationResult
from planner.errors import PlannerError
from planner.runtime.runs.cache import EvaluationCache
from planner.ports.operation import object_schema
from planner.ports.tasks import ScenarioTask
from planner.plugins.outer.spacecraft.orbit_windows import materialize_window, search_windows
from planner.storage.local_project_store import digest


class SearchOrbitWindows(ScenarioTask):
    """Геометрический поиск по загруженной OEM; без обращения к SOAP."""

    TASK = "search_orbit_windows"
    PARAMETERS_SCHEMA = object_schema({
        **{key: {'type': 'string'} for key in ('orbit_path', 'search_start_utc', 'search_end_utc')},
        **{key: {'type': 'number'} for key in ('max_mean_projection_m', 'search_step_s', 'max_gap_s')},
        'max_search_samples': {'type': 'integer'}, 'source_id': {'type': ['string', 'null']}},
        required=('orbit_path', 'search_start_utc', 'search_end_utc', 'max_mean_projection_m', 'search_step_s', 'max_gap_s'),
        error_code='0838_ORBIT_SEARCH_INVALID')
    RESULT_TYPES = (CandidateSearchResult,)
    RESULT_FORMATS = ('orbit-windows-1.0',)

    def run_experimentintent(self, obj, attributes):
        """orbit_path относителен files проекта; длина окна равна горизонту задачи."""
        required = ("orbit_path", "search_start_utc", "search_end_utc", "max_mean_projection_m", "search_step_s", "max_gap_s")
        if any(key not in attributes for key in required):
            raise PlannerError("ORBIT_SEARCH_INVALID", "Задайте файл, границы UTC, шаг, порог проекции и max_gap_s")
        return self.keep(search_windows(self.planner.materialize(obj), self.planner.artifact_store, self.planner.project.name,
            **{key: attributes[key] for key in required}, max_search_samples=attributes.get("max_search_samples", 1_000_000),
            source_id=attributes.get('source_id')))


class MaterializeOrbitWindow(ScenarioTask):
    """Создать задачу для одного геометрического кандидата и подготовить таблицу SOAP."""

    TASK = "materialize_orbit_window"
    PARAMETERS_SCHEMA = object_schema({'candidate_index': {'type': 'integer'}, 'soap_step_s': {'type': 'number'},
        'max_rows': {'type': 'integer'}}, required=('candidate_index', 'soap_step_s'), error_code='0822_ORBIT_CANDIDATE_INVALID')
    RESULT_TYPES = (ExperimentIntent,)
    INPUT_FORMATS: ClassVar = {"candidatesearchresult": ("orbit-windows-1.0",)}

    def run_candidatesearchresult(self, obj, attributes):
        """candidate_index и soap_step_s задаются явно; max_rows ограничивает размер OEM."""
        if "candidate_index" not in attributes or "soap_step_s" not in attributes:
            raise PlannerError("ORBIT_CANDIDATE_INVALID", "Укажите candidate_index и soap_step_s")
        return self.keep(materialize_window(self.planner.materialize(obj), self.planner.artifact_store, self.planner.project.name,
            candidate_index=attributes["candidate_index"], soap_step_s=attributes["soap_step_s"],
            max_rows=attributes.get("max_rows", 2_000_000)))


class CompareOrbitWindows(ScenarioTask):
    """Серверный L1: оценить заданные окна через штатный L2–L4 и выделить Pareto front."""

    TASK = "compare_orbit_windows"
    PARAMETERS_SCHEMA = object_schema({'candidate_indices': {'type': 'array', 'minItems': 1, 'uniqueItems': True,
        'items': {'type': 'integer', 'minimum': 0}}, 'soap_step_s': {'type': 'number'},
        'max_rows': {'type': 'integer'}, 'repair_limit': {'type': 'integer', 'minimum': 0, 'maximum': 100}},
        required=('candidate_indices', 'soap_step_s'), error_code='0822_ORBIT_CANDIDATE_INVALID')
    RESULT_TYPES = (OptimizationResult,)
    INPUT_FORMATS: ClassVar = {"candidatesearchresult": ("orbit-windows-1.0",)}

    def run_candidatesearchresult(self, obj, attributes):
        """Никакого physics proxy: infeasible окна исключаются, оценки кэшируются для resume."""
        if self.planner.run_directory is None:
            raise PlannerError("RUN_CONTEXT_REQUIRED", "Сравнение требует durable run directory")
        obj = self.planner.materialize(obj)
        indices = attributes.get("candidate_indices")
        if (not isinstance(indices, list) or not indices or any(type(i) is not int or not 0 <= i < len(obj.candidates) for i in indices)
                or len(indices) != len(set(indices)) or "soap_step_s" not in attributes):
            raise PlannerError("ORBIT_CANDIDATE_INVALID", "Нужны уникальные candidate_indices и soap_step_s")
        specs = obj.intent.scenario.config.get("objectives", [])
        if (not specs or len({s["name"] for s in specs}) != len(specs)
                or any(s["direction"] not in {"min", "max"} for s in specs)):
            raise PlannerError("OBJECTIVE_INVALID", "Задайте отдельные цели и направления min/max")
        from planner.runtime.engines.dependencies import require_module
        sorting = require_module('pymoo.util.nds.non_dominated_sorting', extra='models')
        identity = digest({"search": obj.to_dict(), "parameters": attributes})
        cache = EvaluationCache(self.planner.run_directory / "orbit-windows" / identity,
                                versions=self.planner.engine_context.software_manifest(),
                                input_provider=self.planner.engine_context.evaluation_inputs)
        records, feasible = [], []
        for index in indices:
            if self.planner.control:
                self.planner.control()
            intent = self.planner.run_task(obj, candidate_index=index,
                soap_step_s=attributes["soap_step_s"], max_rows=attributes.get("max_rows", 2_000_000), task='materialize_orbit_window')
            evaluation, key = cache.evaluate(intent, lambda candidate: self.planner.evaluate(
                candidate, repair_limit=attributes.get("repair_limit", 3)))
            # Worker мог остановиться после записи cache до commit проекта.
            # Восстанавливаем именованные результаты, чтобы UI ссылки оставались рабочими.
            for entity in (evaluation.schedule, evaluation):
                if entity.name not in {item.name for item in self.planner.project.get_items()}:
                    self.planner.project.add_item(entity)
            if evaluation.feasible and ((evaluation.science is None and any(s['source'] == 'science' for s in specs)) or any(
                    type(evaluation.objectives.get(s["name"])) not in (int, float)
                    or not math.isfinite(evaluation.objectives[s["name"]]) for s in specs)):
                raise PlannerError("OBJECTIVE_UNAVAILABLE", "Допустимое окно требует конечных выбранных критериев и запрошенного L4")
            record = {"candidate_index": index, "epoch_utc": intent.scenario.epoch_utc,
                "intent": intent.name, "evaluation": evaluation.name, "cache_key": key,
                "schedule": evaluation.schedule.name, "feasible": evaluation.feasible,
                "objectives": evaluation.objectives}
            records.append(record)
            if evaluation.feasible:
                feasible.append(record)
            if self.planner.progress:
                self.planner.progress({"completed_windows": len(records), "window_count": len(indices)})
        front = []
        if feasible:
            scores = np.array([[row["objectives"][s["name"]] * (1 if s["direction"] == "min" else -1)
                                for s in specs] for row in feasible])
            front = [feasible[i] for i in sorting.NonDominatedSorting().do(scores, only_non_dominated_front=True)]
        return self.keep(OptimizationResult(name="orbit-comparison", mode="pareto", results={
            "front": front, "records": records, "feasible_count": len(feasible), "evaluation_count": len(records),
            "engine": "L2-L4 explicit orbit window comparison", "identity": identity, "objectives": specs,
            "unexamined_candidates": sorted(set(range(len(obj.candidates))) - set(indices)),
            "scope": "specified windows and supplied within-session decisions; not a global optimum"}))


TASKS = (SearchOrbitWindows, MaterializeOrbitWindow, CompareOrbitWindows)
