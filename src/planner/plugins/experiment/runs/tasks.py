"""Common protocol, comparison and publication tasks on the existing MSB surface."""

import mimetypes
from copy import deepcopy
from datetime import UTC, datetime

from planner.domain import DataProduct, MissionProject
from planner.errors import PlannerError
from planner.plugins.experiment.runs.export import archive_export, export_saved
from planner.plugins.experiment.runs.results import (
    analysis_product,
    _compare_validated,
    read_analysis,
    read_run,
)
from planner.plugins.experiment.experiments import (
    PROTOCOL_FORMAT,
    ExperimentProtocol,
    read_protocol,
)
from planner.ports.operation import object_schema
from planner.ports.schema import packaged_validator
from planner.ports.tasks import project_task
from planner.storage.local_project_store import artifact_staging


def _freeze(task, protocol, *, initial=False):
    definition = protocol.to_dict()
    if initial and (definition["revision"] != 1 or definition["parent_protocol_hash"] is not None):
        raise PlannerError("EXPERIMENT_REVISION_INVALID", "Создание начинается с revision=1; изменения через revise_experiment_protocol")
    for item in task.planner.project.get_items():
        if isinstance(item, DataProduct) and item.format_id == PROTOCOL_FORMAT:
            existing = read_protocol(task.planner.materialize(item))
            old = existing.to_dict()
            if (old["protocol_id"], old["revision"]) == (definition["protocol_id"], definition["revision"]):
                if existing.content_hash != protocol.content_hash:
                    raise PlannerError("EXPERIMENT_REVISION_CONFLICT", "Версия протокола уже заморожена; создайте следующую")
                return item
    return task.keep(DataProduct(name="experiment-protocol", format_id=PROTOCOL_FORMAT, data=definition,
        data_schema=deepcopy(packaged_validator("planner.domain.data", PROTOCOL_FORMAT).schema),
        provenance={"frozen_at_utc": datetime.now(UTC).isoformat(), "registration_scope": "project",
                    "scientific_acceptance": "not_assessed", "protocol_hash": protocol.content_hash,
                    "validity_scope": "structural"}))


@project_task("freeze_experiment_protocol", (MissionProject,), (DataProduct,),
    parameters_schema=object_schema({'protocol': {'type': 'object'}}, required=('protocol',), error_code='0419_EXPERIMENT_REQUEST_INVALID'),
    result_formats=(PROTOCOL_FORMAT,))
def FreezeExperimentProtocol(context, obj, attributes):
    """Зафиксировать гипотезу, входы, метрики, методы и бюджеты до запусков."""
    return _freeze(context, ExperimentProtocol(attributes["protocol"]), initial=True)


@project_task("revise_experiment_protocol", (DataProduct,), (DataProduct,),
    parameters_schema=object_schema({'changes': {'type': 'object', 'minProperties': 1}}, required=('changes',), error_code='0419_EXPERIMENT_REQUEST_INVALID'),
    result_formats=(PROTOCOL_FORMAT,),
    input_format_variants={"DataProduct": (PROTOCOL_FORMAT,)})
def ReviseExperimentProtocol(context, obj, attributes):
    """Сохранить изменённый протокол со ссылкой на предыдущий."""
    protocol = read_protocol(context.planner.materialize(obj))
    return _freeze(context, protocol.revised(**attributes["changes"]))


@project_task("analyze_experiment", (DataProduct,), (DataProduct,),
    parameters_schema=object_schema({'run_names': {'type': 'array', 'minItems': 1,
        'items': {'type': 'string', 'minLength': 1}}}, required=('run_names',), error_code='0419_EXPERIMENT_REQUEST_INVALID'),
    result_formats=('experiment-analysis-1.0',),
    input_format_variants={"DataProduct": (PROTOCOL_FORMAT,)})
def AnalyzeExperiment(context, obj, attributes):
    """Сравнить явно выбранные сохранённые запуски; сохранить отказы и неполные пары."""
    names = attributes["run_names"]
    protocol = read_protocol(context.planner.materialize(obj))
    sources = []
    def records():
        for name in names:
            context.planner.engine_context.check()
            record = read_run(protocol, context.planner.materialize(context.planner.project.get_item(name)))
            sources.append({"name": name, "record_hash": record["record_hash"]})
            yield record
    report = _compare_validated(protocol, records())
    context.planner.engine_context.check()
    return context.keep(analysis_product(report, protocol_name=obj.name, run_sources=sources))


@project_task("experiment_analysis_view", (DataProduct,), (dict,), read_only=True,
    parameters_schema=object_schema(error_code='0419_EXPERIMENT_REQUEST_INVALID'),
    input_format_variants={"DataProduct": ("experiment-analysis-1.0",)})
def ExperimentAnalysisView(context, obj, attributes):
    """Показать сохранённые оценки и ссылки; вычислений и сетевых запросов нет."""
    return read_analysis(context.planner.materialize(obj))


@project_task("export_experiment", (DataProduct,), (DataProduct,),
    parameters_schema=object_schema(error_code='0419_EXPERIMENT_REQUEST_INVALID'),
    result_formats=('experiment-export-1.0',),
    input_format_variants={"DataProduct": ("experiment-analysis-1.0",)})
def ExportExperiment(context, obj, attributes):
    """Построить публикационные файлы из сохранённых оценок, не повторяя эксперимент."""
    report = read_analysis(context.planner.materialize(obj))
    protocol = read_protocol(context.planner.materialize(context.planner.project.get_item(report["protocol_name"])))
    if protocol.content_hash != report["protocol_hash"]:
        raise PlannerError("EXPERIMENT_RESULT_CHANGED", "Протокол отчёта изменился")
    store = context.planner.artifact_store
    if store is None:
        raise PlannerError("RUN_CONTEXT_REQUIRED", "Для экспорта нужен ProjectStore")
    with artifact_staging(store, context.planner.project.name, "experiment-export-") as (temporary, staging_budget):
        directory = temporary / "files"
        directory.mkdir()
        def check():
            context.planner.engine_context.check()
            size = sum(path.stat().st_size for path in temporary.rglob("*") if path.is_file())
            if size > staging_budget:
                raise PlannerError("QUOTA_EXCEEDED", "Недостаточно квоты для экспорта и его CAS-копии")
        def records():
            for source in report["run_sources"]:
                check()
                yield read_run(protocol, context.planner.materialize(context.planner.project.get_item(source["name"])))
        manifest = export_saved(protocol.to_dict(), report, records(), directory, check=check)
        bundle = temporary / "publication.zip"
        archive_export(directory, bundle, check=check)
        check()
        artifacts = {path.name: store.put_artifact_file(context.planner.project.name, path, role="experiment-publication",
            media_type=mimetypes.guess_type(path.name)[0] or "application/octet-stream")
            for path in [*sorted(directory.iterdir()), bundle]}
    return context.keep(DataProduct(name="experiment-export", format_id="experiment-export-1.0", data=manifest,
        data_schema={"type": "object", "required": ["protocol_hash", "analysis_hash", "record_hashes", "files"]},
        artifacts=artifacts, provenance={"source_analysis": obj.name, "analysis_hash": report["analysis_hash"],
                                         "protocol_hash": protocol.content_hash}))


TASKS = (FreezeExperimentProtocol, ReviseExperimentProtocol, AnalyzeExperiment, ExperimentAnalysisView, ExportExperiment)
