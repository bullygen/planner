"""Поиск и выбор исходного опыта через общие операции MSB в Python и HTTP."""

import re
from copy import deepcopy
from pathlib import Path
from planner.runtime.engines.optimization import run_optimizer
from planner.domain import DataProduct, ExperimentIntent, OptimizationResult, PipelineDefinition
from planner.errors import PlannerError
from planner.plugins.experiment.experiment_system import SYSTEM_FORMAT, rename_references, system_product, system_schema
from planner.plugins.experiment.design.bindings import BINDINGS_FORMAT, bind_system
from planner.plugins.experiment.design.variables import DESIGN_KEY, design_schema
from planner.plugins.experiment.design.search import SystemDesignEvaluator, checked_candidate
from planner.ports.operation import object_schema
from planner.ports.tasks import project_task
from planner.storage.local_project_store import digest, safe_path


@project_task("optimize_experiment_system", (DataProduct,), (OptimizationResult,),
    parameters_schema=object_schema(design_schema()["properties"]),
    input_format_variants={"DataProduct": (SYSTEM_FORMAT, BINDINGS_FORMAT)})
def OptimizeExperimentSystem(context, obj, attributes):
    """Исследовать объявленные параметры и участников исходного состава."""
    obj = context.planner.materialize(obj)
    definition = obj.data if obj.format_id == SYSTEM_FORMAT else obj.data.get("system", {})
    settings = definition.get("optimization", {})
    attributes = {**settings, **attributes}
    if context.planner.run_directory is None:
        raise PlannerError("RUN_DIRECTORY_REQUIRED", "Для сохраняемого поиска нужен каталог расчёта")
    mode = attributes.get("mode", "pareto")
    bound = (
        bind_system(context.planner, obj)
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
    directory = Path(context.planner.run_directory) / "system-design" / key
    evaluator = SystemDesignEvaluator(
        context.planner,
        bound,
        attributes.get("variables"),
        directory,
        engine=engine_name,
        repair_limit=attributes.get("repair_limit", 3),
    )
    engine = context.planner.registry.resolve("outer", evaluator.intent.snapshot)
    result = run_optimizer(
        engine,
        evaluator.intent,
        {"mode": mode, "variables": evaluator.decisions, "parameters": attributes.get("parameters", {})},
        evaluator,
        directory / "search",
        control=context.planner.control,
        progress=context.planner.progress,
    )
    evaluator._proposal(evaluator.intent)
    artifacts, published = [], {}
    summaries = [result]
    if mode == "extrema":
        summaries = [result[spec["name"]] for spec in evaluator.intent.snapshot.config["objectives"]]
    for summary in summaries:
        for point in summary["front"]:
            source, payload, sha = evaluator.candidate(point)
            point["values"] = payload["values"]
            point["candidate_sha256"] = sha
            if context.planner.artifact_store is not None:
                if sha not in published:
                    ref = context.planner.artifact_store.put_artifact_file(
                        context.planner.project.name,
                        source,
                        role="experiment-design",
                        media_type="application/json",
                    )
                    artifacts.append(ref)
                    published[sha] = ref.sha256
                point["candidate_artifact"] = published[sha]
    from planner.plugins.scheduler.planning_metrics import METRIC_TITLES

    criteria = deepcopy(evaluator.intent.snapshot.config["objectives"])
    for spec in criteria:
        if spec["source"] == "planning" and spec["metric"] in METRIC_TITLES:
            spec.setdefault("title", METRIC_TITLES[spec["metric"]])
    metadata = {
        "directory": key,
        "variables": evaluator.variables,
        "binding_hash": bound.provenance["binding_hash"],
        "identity": evaluator.identity,
        "descriptions": design_descriptions(context.planner, evaluator.snapshots, evaluator.variables, system_schema()),
        "objectives": criteria,
    }
    return context.keep(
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
    return checked_candidate(planner, raw, point, point["candidate_sha256"])


@project_task("select_experiment_design", (OptimizationResult,), (DataProduct,),
    parameters_schema=object_schema({'index': {'type': 'integer', 'minimum': 0},
                                       'objective': {'type': ['string', 'null']}}),
    publication_types=(ExperimentIntent, PipelineDefinition))
def SelectExperimentDesign(context, obj, attributes):
    """Сохранить выбранный состав и его физические входы как отдельные объекты."""
    payload = design_candidate(context.planner, obj, **attributes)
    from planner.plugins.experiment.design.bindings import read_bound_system, restore_model

    bound = DataProduct.from_dict(payload["bindings"])
    from planner.runtime.system.workflow import read_workflow
    bound_data = read_bound_system(bound, require_complete=True)
    workflow = read_workflow(context.planner, bound_data)
    if workflow is not None:
        workflow.provenance['source_workflow'] = {
            'name': workflow.name, 'hash': bound_data['workflow']['hash']}
    renames = {}
    prepared = []
    for name in bound_data["inputs"]:
        source, _ = restore_model(context.planner, bound_data, name)
        source.provenance["system_design_input"] = {
            "input_ref": name,
            "candidate_id": payload["evaluation"]["provenance"][DESIGN_KEY]["candidate_id"],
        }
        # Все входы проверены и восстановлены до первого изменения проекта.
        prepared.append((name, source))
    for name, source in prepared:
        renames[name] = context.keep(source).name
    definition = bound_data["system"]
    if workflow is not None:
        definition['workflow_ref'] = context.keep(workflow).name
    rename_references(definition, renames)
    product = system_product("selected-design", definition)
    product.provenance[DESIGN_KEY] = deepcopy(payload["evaluation"]["provenance"][DESIGN_KEY])
    return context.keep(product)


def design_descriptions(planner, snapshots, variables, system_schema):
    """Единицы берутся из объявленной формы или параметров модуля; неизвестные не выводятся из имени."""
    from planner.runtime.catalogue.input_forms import forms

    available = forms(planner.registry.application_plugins())

    def describe(target):
        path = target["path"]
        if target.get("input_ref") is None:
            schema = system_schema
        else:
            source = snapshots[target["input_ref"]]
            form = available.get(source.get("provenance", {}).get("input_form"))
            schema = form.schema if form else {}
            if "module_parameters" in path:
                index = path.index("module_parameters")
                profile = source.get('snapshot', {}).get("profile", {})
                roles = [
                    role
                    for role in ("twin", "observation", "science")
                    if profile.get(role) == path[index + 1]
                ]
                if len(roles) == 1:
                    schema = planner.registry.get(roles[0], path[index + 1]).spec.capabilities.get(
                        "parameters_schema", {}
                    )
                    path = path[index + 2 :]
        for key in path:
            if not isinstance(schema, dict):
                schema = {}
                break
            if type(key) is int:
                prefix = schema.get("prefixItems", [])
                schema = prefix[key] if key < len(prefix) else schema.get("items", {})
            else:
                schema = schema.get("properties", {}).get(key, schema.get("additionalProperties", {}))
        return {
            **deepcopy(target),
            "title": schema.get("title") if isinstance(schema, dict) else None,
            "unit": schema.get("x-unit") if isinstance(schema, dict) else None,
        }

    result = {}
    for spec in variables:
        fields = [describe(target) for target in spec.get("targets", [])]
        units = {field["unit"] for field in fields}
        result[spec["name"]] = {
            "fields": fields,
            "unit": next(iter(units)) if len(units) == 1 else None,
            "kind": spec["kind"],
        }
    return result
