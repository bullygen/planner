"""MSB только antennaarray: каталог, кандидаты, события и локальный поиск; без SOAP."""

import math

from mission_planner.domain import (
    DataProduct,
    ExperimentIntent,
    MissionAllocation,
    OptimizationResult,
    PlanEvaluation,
    ScheduleCandidate,
)
from mission_planner.domain.objectives import objective_units
from mission_planner.errors import PlannerError
from mission_planner.physics.astrometry.icrf3 import ICRF3_SX_URL, parse_icrf3_sx
from mission_planner.ports.operation import object_schema
from mission_planner.ports.tasks import ScenarioTask
from mission_planner.plugins.scheduler.antenna.antenna_candidates import candidate_intent, propose_scan_intents
from mission_planner.plugins.science.data_products import antenna_catalogue
from mission_planner.storage.local_project_store import safe_path


class ImportIcrf3(ScenarioTask):
    """Импортировать загруженный ICRF3 S/X в неизменяемый каталог проекта."""

    TASK = "import_icrf3"
    PARAMETERS_SCHEMA = object_schema({'file_path': {'type': 'string'}, 'max_sources': {'type': 'integer'}},
        required=('file_path',), error_code='CATALOGUE_INPUT_REQUIRED')
    RESULT_TYPES = (DataProduct,)

    def run_experimentintent(self, obj, attributes):
        """Выбранная задача определяет сценарий; файл берётся из files текущего проекта."""
        if obj.scenario.scenario != "antennaarray":
            raise PlannerError("ANTENNA_SCENARIO_INVALID", "Импорт предназначен для антенной задачи")
        return self._import(attributes)

    def run_missionproject(self, obj, attributes):
        """Python API позволяет импортировать каталог до создания первого intent."""
        return self._import(attributes)

    def _import(self, attributes):
        store, project_id = self.planner.artifact_store, self.planner.project.name
        if store is None or "file_path" not in attributes:
            raise PlannerError("CATALOGUE_INPUT_REQUIRED", "Укажите file_path внутри files проекта и ProjectStore")
        path = safe_path(store.project_path(project_id) / "files", attributes["file_path"])
        if path.stat().st_size > 8_000_000:
            raise PlannerError("ICRF3_INPUT_INVALID", "Файл ICRF3 превышает 8 MB")
        data = path.read_bytes()
        sources = parse_icrf3_sx(data, max_sources=attributes.get("max_sources", 10000))
        artifact = store.put_artifact(project_id, data, role="icrf3-sx", media_type="text/plain")
        return self.keep(antenna_catalogue(name="icrf3-sx", artifact=artifact, sources=sources,
            provenance={"source_url": ICRF3_SX_URL, "format": "IERS ICRF3 S/X", "source_sha256": artifact.sha256}))


class GenerateAntennaCandidates(ScenarioTask):
    """Сохранить новую задачу из явных ScanIntent либо воспроизводимых предложений."""

    TASK = "generate_antenna_candidates"
    PARAMETERS_SCHEMA = object_schema({'catalogue_name': {'type': 'string'}, 'scan_intents': {'type': 'array'},
        'proposal': {'type': 'object'}}, required=('catalogue_name',), error_code='ANTENNA_CANDIDATES_INVALID') | {
            'oneOf': [{'required': ['scan_intents']}, {'required': ['proposal']}]}
    RESULT_TYPES = (ExperimentIntent,)

    def run_experimentintent(self, obj, attributes):
        """catalogue_name обязателен; ровно один из scan_intents/proposal."""
        if "catalogue_name" not in attributes or ("scan_intents" in attributes) == ("proposal" in attributes):
            raise PlannerError("ANTENNA_CANDIDATES_INVALID", "Укажите catalogue_name и ровно один из scan_intents/proposal")
        catalogue = self.planner.materialize(self.planner.project.get_item(attributes["catalogue_name"]))
        if obj.scenario.scenario != "antennaarray":
            raise PlannerError("ANTENNA_SCENARIO_INVALID", "Генерация предназначена для антенной сети")
        proposal = attributes.get("proposal")
        requests = attributes.get("scan_intents")
        if proposal is not None:
            try:
                requests = propose_scan_intents(obj.scenario, **proposal)
            except TypeError as error:
                raise PlannerError("ANTENNA_CANDIDATES_INVALID", "Проверьте поля proposal по документации") from error
        return self.keep(candidate_intent(self.planner.materialize(obj), catalogue, requests, proposal=proposal))


class AllocateAntennaWindows(ScenarioTask):
    """Сохранить календарные окна антенной задачи до L2/L3 уточнения."""

    TASK = "allocate_antenna_windows"
    PARAMETERS_SCHEMA = object_schema({'windows': {'type': ['array', 'null']},
        'window_duration_s': {'type': ['number', 'null']}, 'max_windows': {'type': 'integer'}})
    RESULT_TYPES = (MissionAllocation,)

    def run_experimentintent(self, obj, attributes):
        """Далее refine_mission уточняет одно окно и сохраняет MissionProgress."""
        from mission_planner.plugins.outer.antenna.antenna import allocate_antenna
        return self.keep(allocate_antenna(self.planner.materialize(obj), **attributes))


class ApplyAntennaEvent(ScenarioTask):
    """Сохранить событие, историю и новое продолжение антенного плана."""

    TASK = "apply_antenna_event"
    PARAMETERS_SCHEMA = object_schema({'event': {'type': 'object'}, 'window_s': {'type': 'array'},
        'goal_ids': {'type': ['array', 'null']}, 'release_future_locks': {'type': 'boolean'},
        'pareto': {'type': ['object', 'null']}}, required=('event',))
    RESULT_TYPES = (ScheduleCandidate,)
    PUBLICATION_TYPES = (PlanEvaluation, OptimizationResult)

    def run_schedulecandidate(self, obj, attributes):
        """event обязателен; window_s, goal_ids, release_future_locks и pareto — явные настройки."""
        from mission_planner.plugins.scheduler.checker import check_schedule
        from mission_planner.plugins.scheduler.antenna.antenna_events import prepare_antenna_event, repair_antenna_event
        draft, receipt = prepare_antenna_event(self.planner.materialize(obj), attributes["event"],
                                               release_future_locks=attributes.get("release_future_locks", False))
        # L2 и перебор L1 используют checkpoint/ArtifactRef, не копии всей
        # исполненной истории. L3/L4 материализуют её по запросу.
        draft = self.keep(draft)
        quantum = draft.scenario.time_quantum_s
        window = attributes.get("window_s", [math.ceil(receipt["resume_s"] / quantum) * quantum,
                                              math.floor(draft.scenario.horizon_s / quantum) * quantum])
        scheduler = self.engine("scheduler", draft.scenario)
        if "window_s" not in attributes and window[0] >= window[1]:
            result = check_schedule(draft, dynamics=True)
            result.diagnostics["antenna_event"] = dict(receipt, window_s=window, goal_ids=[],
                                                       outcome="complete" if result.status == "FEASIBLE" else "unconfirmed")
        else:
            result = repair_antenna_event(draft, receipt, scheduler, window_s=window, goal_ids=attributes.get("goal_ids"))
        receipt = result.diagnostics["antenna_event"]
        options = attributes.get("pareto")
        receipt["pareto_status"] = "not_requested"
        if options is not None:
            trigger = options.get("trigger", "infeasible")
            if trigger not in ("always", "infeasible"):
                raise PlannerError("ANTENNA_EVENT_PARETO_INVALID", "trigger: always или infeasible")
            if receipt["goal_ids"] and (trigger == "always" or result.status != "FEASIBLE"):
                optimized = self._pareto(draft, receipt, scheduler, options)
                receipt.update(pareto_status="computed", optimization_ref=optimized.name)
            else:
                receipt["pareto_status"] = "not_needed"
        return self.keep(result)

    def _pareto(self, draft, receipt, scheduler, options):
        """Локальный L1 меняет будущие scans; каждый вариант проходит L2/L3/L4."""
        from mission_planner.domain import ExperimentIntent, OptimizationResult, PlanEvaluation
        from mission_planner.operations.workflow import objective_values
        from mission_planner.plugins.scheduler.antenna.antenna_events import repair_antenna_event
        if self.planner.run_directory is None:
            raise PlannerError("RUN_CONTEXT_REQUIRED", "Pareto требует каталог durable run")
        variables = options["variables"]
        for variable in variables:
            kind, goal_id, bounds = variable.get("kind"), variable.get("goal_id"), variable.get("bounds", [])
            if kind not in ("preferred_start", "duration", "source_choice", "station_subset_choice") or goal_id not in receipt["goal_ids"]:
                raise PlannerError("ANTENNA_EVENT_PARETO_INVALID", "Переменные L1 должны относиться к выбранным будущим scans")
            if len(bounds) != 2 or any(type(value) not in (int, float) or not math.isfinite(value) for value in bounds) or bounds[0] >= bounds[1]:
                raise PlannerError("ANTENNA_EVENT_PARETO_INVALID", "Задайте конечные возрастающие bounds")
            if kind == "preferred_start" and not receipt["window_s"][0] <= bounds[0] < bounds[1] <= receipt["window_s"][1] - draft.goals.get(goal_id).duration_s:
                raise PlannerError("ANTENNA_EVENT_PARETO_INVALID", "Старты должны лежать в выбранном будущем окне")
            if kind == "duration":
                lower, upper = draft.scenario.config["scan_duration_range_s"]
                if not lower <= bounds[0] < bounds[1] <= upper:
                    raise PlannerError("ANTENNA_EVENT_PARETO_INVALID", "Экспозиции должны лежать в разрешённом диапазоне scan")
        intent = ExperimentIntent(name="antenna-event-search", scenario=draft.scenario.clone(), goals=draft.goals.clone(),
                                  blocks=[block.clone() for block in draft.blocks], decisions=draft.repaired_decisions,
                                  seed=draft.scenario.seed)

        def evaluate(candidate):
            local = draft.clone()
            local.goals, local.repaired_decisions = candidate.goals.clone(), candidate.decisions
            # Старые свободные placements — лишь начальное приближение GDS.
            # Фактические source/resources/duration декодируются из новых goals.
            try:
                checked = repair_antenna_event(local, receipt, scheduler, window_s=receipt["window_s"], goal_ids=receipt["goal_ids"])
            except PlannerError as error:
                if error.code != "GOAL_WINDOW_EMPTY":
                    raise
                from mission_planner.domain import Violation
                local.set({"status": "INFEASIBLE", "checked_hash": None,
                           "violations": [Violation(name="event-window", code=error.code, message=error.message)]})
                return self.keep(PlanEvaluation(name="antenna-event-infeasible", schedule=local, feasible=False))
            if checked.status != "FEASIBLE":
                return self.keep(PlanEvaluation(name="antenna-event-infeasible", schedule=checked, feasible=False))
            execution = self.planner.simulate(checked, seed=candidate.seed)
            if not execution.success:
                return self.keep(PlanEvaluation(name="antenna-event-infeasible", schedule=checked, feasible=False, twin=execution))
            data = self.planner.synthesize(execution, seed=candidate.seed)
            science = self.planner.infer(data)
            robustness = self.planner.assess(checked, **candidate.scenario.config["robustness"]).summary if candidate.scenario.config.get("robustness") else {}
            values = objective_values(checked, science, self.planner.materialize(execution), robustness,
                                      observation=self.engine("observation", checked.scenario))
            return self.keep(PlanEvaluation(name="antenna-event-evaluation", schedule=checked, feasible=True,
                                            twin=execution, science=science, robustness=robustness, objectives=values,
                                            objective_units=objective_units(checked.scenario)))

        result = self.engine("outer", draft.scenario).optimize(intent, variables, evaluate,
            self.planner.run_directory / "antenna-event-pareto", mode="pareto",
            generations=options.get("generations", 10), population=options.get("population", 24),
            control=self.planner.control, progress=self.planner.progress)
        return self.keep(OptimizationResult(name="antenna-event-pareto", mode="pareto", results=result))


TASKS = (ImportIcrf3, GenerateAntennaCandidates, AllocateAntennaWindows, ApplyAntennaEvent)
