"""Поиск и выбор исходного опыта через общие операции MSB в Python и HTTP."""

import re
from copy import deepcopy
from pathlib import Path
from typing import ClassVar

from planner.runtime.engines.optimization import run_optimizer
from planner.domain import DataProduct, ExperimentIntent, OptimizationResult, PipelineDefinition
from planner.errors import PlannerError
from planner.plugins.experiment.experiment_system import SYSTEM_FORMAT, system_product, system_schema
from planner.plugins.experiment.design.bindings import BINDINGS_FORMAT, bind_system
from planner.plugins.experiment.design.variables import DESIGN_KEY
from planner.plugins.experiment.design.search import SystemDesignEvaluator, checked_candidate
from planner.ports.operation import object_schema
from planner.ports.tasks import ScenarioTask
from planner.storage.local_project_store import digest, safe_path


class OptimizeExperimentSystem(ScenarioTask):
    """Исследовать объявленные параметры и участников исходного состава."""

    TASK = "optimize_experiment_system"
    PARAMETERS_SCHEMA = object_schema({'variables': {'type': 'array'}, 'engine': {'type': 'string', 'minLength': 1},
        'mode': {'enum': ['pareto', 'extrema']}, 'parameters': {'type': 'object'},
        'repair_limit': {'type': 'integer', 'minimum': 0, 'maximum': 100}})
    RESULT_TYPES = (OptimizationResult,)
    INPUT_FORMATS: ClassVar = {"dataproduct": (SYSTEM_FORMAT, BINDINGS_FORMAT)}

    def run_dataproduct(self, obj, attributes):
        obj = self.planner.materialize(obj)
        definition = obj.data if obj.format_id == SYSTEM_FORMAT else obj.data.get("system", {})
        if not isinstance(definition.get("optimization", {}), dict):
            raise PlannerError("SYSTEM_DESIGN_INVALID", "Настройки поиска должны быть объектом")
        attributes = {**deepcopy(definition.get("optimization", {})), **attributes}
        if set(attributes) - {"variables", "engine", "mode", "parameters", "repair_limit"}:
            raise PlannerError(
                "SYSTEM_DESIGN_INVALID", "Задайте переменные, движок, режим и параметры поиска"
            )
        if self.planner.run_directory is None:
            raise PlannerError("RUN_DIRECTORY_REQUIRED", "Для сохраняемого поиска нужен каталог расчёта")
        mode = attributes.get("mode", "pareto")
        if mode not in ("pareto", "extrema"):
            raise PlannerError("SYSTEM_DESIGN_INVALID", "Поиск состава поддерживает pareto и extrema")
        bound = (
            bind_system(self.planner, obj)
            if obj.format_id == SYSTEM_FORMAT
            else obj
        )
        engine_name = attributes.get("engine", "nsga")
        # Увеличение числа поколений использует прежний штатный checkpoint.
        key = digest(
            {
                "bound": bound.provenance.get("binding_hash"),
                "variables": attributes.get("variables"),
                "engine": engine_name,
                "mode": mode,
                "repair_limit": attributes.get("repair_limit", 3),
            }
        )
        directory = Path(self.planner.run_directory) / "system-design" / key
        evaluator = SystemDesignEvaluator(
            self.planner,
            bound,
            attributes.get("variables"),
            directory,
            engine=engine_name,
            repair_limit=attributes.get("repair_limit", 3),
        )
        engine = self.planner.registry.resolve("outer", evaluator.intent.scenario)
        result = run_optimizer(
            engine,
            evaluator.intent,
            {"mode": mode, "variables": evaluator.decisions, "parameters": attributes.get("parameters", {})},
            evaluator,
            directory / "search",
            control=self.planner.control,
            progress=self.planner.progress,
        )
        evaluator._proposal(evaluator.intent)
        artifacts, published = [], {}
        summaries = [result]
        if mode == "extrema":
            summaries = [result[spec["name"]] for spec in evaluator.intent.scenario.config["objectives"]]
        for summary in summaries:
            for point in summary["front"]:
                source, payload, sha = evaluator.candidate(point)
                point["values"] = payload["values"]
                point["candidate_sha256"] = sha
                if self.planner.artifact_store is not None:
                    if sha not in published:
                        ref = self.planner.artifact_store.put_artifact_file(
                            self.planner.project.name,
                            source,
                            role="experiment-design",
                            media_type="application/json",
                        )
                        artifacts.append(ref)
                        published[sha] = ref.sha256
                    point["candidate_artifact"] = published[sha]
        from planner.plugins.experiment.forms.design import design_descriptions
        from planner.plugins.scheduler.planning_metrics import METRIC_TITLES

        criteria = deepcopy(evaluator.intent.scenario.config["objectives"])
        for spec in criteria:
            if spec["source"] == "planning" and spec["metric"] in METRIC_TITLES:
                spec.setdefault("title", METRIC_TITLES[spec["metric"]])
        metadata = {
            "directory": key,
            "variables": evaluator.variables,
            "binding_hash": bound.provenance["binding_hash"],
            "identity": evaluator.identity,
            "descriptions": design_descriptions(self.planner, evaluator.snapshots, evaluator.variables, system_schema()),
            "objectives": criteria,
        }
        return self.keep(
            OptimizationResult(
                name="system-design",
                mode=mode,
                results=result,
                artifacts=artifacts,
                provenance={DESIGN_KEY: metadata},
            )
        )


def design_candidate(planner, result, index=0, *, objective=None):
    """Прочитать один выполненный опыт: исходные входы, проект и физическую оценку.

    При работе с ProjectStore данные переносимы вместе с проектом. В блокноте
    без хранилища используется только каталог текущего ``run_directory``.
    Произвольные пути из объекта результата не открываются.
    """
    result = planner.materialize(result)
    if not isinstance(result, OptimizationResult) or DESIGN_KEY not in result.provenance:
        raise PlannerError("SYSTEM_DESIGN_RESULT_REQUIRED", "Нужен результат поиска по составу")
    if result.mode == "pareto" and objective is None:
        summary = result.results
    elif result.mode == "extrema" and isinstance(objective, str) and objective in result.results:
        summary = result.results[objective]
    else:
        raise PlannerError("SYSTEM_DESIGN_INVALID", "Для extrema выберите критерий, для pareto он не нужен")
    if type(index) is not int or not 0 <= index < len(summary["front"]):
        raise PlannerError("SYSTEM_DESIGN_INVALID", "Укажите существующий номер точки фронта")
    point = summary["front"][index]
    if "candidate_artifact" in point:
        references = [ref for ref in result.artifacts if ref.sha256 == point["candidate_artifact"]]
        if len(references) != 1 or planner.artifact_store is None:
            raise PlannerError("SYSTEM_DESIGN_STORAGE_REQUIRED", "Нужно хранилище сохранённого проекта")
        raw = planner.artifact_store.read_artifact(planner.project.name, references[0])
    else:
        key, sha = result.provenance[DESIGN_KEY]["directory"], point["candidate_sha256"]
        if planner.run_directory is None or any(
            not isinstance(value, str) or not re.fullmatch("[0-9a-f]{64}", value) for value in (key, sha)
        ):
            raise PlannerError("SYSTEM_DESIGN_STORAGE_REQUIRED", "Нужен исходный каталог расчёта")
        raw = safe_path(
            Path(planner.run_directory), f"system-design/{key}/candidates/{sha}.json"
        ).read_bytes()
    return checked_candidate(raw, point, point["candidate_sha256"])


class SelectExperimentDesign(ScenarioTask):
    """Сохранить выбранный состав и его физические входы как отдельные объекты."""

    TASK = "select_experiment_design"
    PARAMETERS_SCHEMA = object_schema({'index': {'type': 'integer', 'minimum': 0},
                                       'objective': {'type': ['string', 'null']}})
    RESULT_TYPES = (DataProduct,)
    PUBLICATION_TYPES = (ExperimentIntent, PipelineDefinition)

    def run_optimizationresult(self, obj, attributes):
        if set(attributes) - {"index", "objective"}:
            raise PlannerError("SYSTEM_DESIGN_INVALID", "Допустимы номер варианта и критерий для extrema")
        payload = design_candidate(self.planner, obj, **attributes)
        from planner.plugins.experiment.design.bindings import read_bound_system, restore_model

        bound = DataProduct.from_dict(payload["bindings"])
        from planner.runtime.system.workflow import read_workflow
        bound_data = read_bound_system(bound, require_complete=True)
        workflow = read_workflow(self.planner, bound_data)
        if workflow is not None:
            workflow.provenance['source_workflow'] = {
                'name': workflow.name, 'hash': bound_data['workflow']['hash']}
        renames = {}
        prepared = []
        for name in payload["inputs"]:
            source, _ = restore_model(self.planner, bound_data, name)
            source.provenance["system_design_input"] = {
                "input_ref": name,
                "candidate_id": payload["evaluation"]["provenance"][DESIGN_KEY]["candidate_id"],
            }
            # Все входы проверены и восстановлены до первого изменения проекта.
            prepared.append((name, source))
        for name, source in prepared:
            renames[name] = self.keep(source).name
        definition = deepcopy(payload["system"])
        if workflow is not None:
            definition['workflow_ref'] = self.keep(workflow).name
        for section in ("model_bindings", "components", "connections"):
            for row in definition.get(section, []):
                if row.get("input_ref") in renames:
                    row["input_ref"] = renames[row["input_ref"]]
        product = system_product("selected-design", definition)
        product.provenance[DESIGN_KEY] = deepcopy(payload["evaluation"]["provenance"][DESIGN_KEY])
        return self.keep(product)
