"""Common protocol, comparison and publication tasks on the existing MSB surface."""

import mimetypes
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import ClassVar

from mission_planner.domain import DataProduct
from mission_planner.errors import PlannerError
from mission_planner.plugins.experiment.experiment_export import archive_export, export_saved
from mission_planner.plugins.experiment.experiment_results import (
    analysis_product,
    compare_runs,
    read_analysis,
    read_run,
)
from mission_planner.plugins.experiment.experiments import (
    PROTOCOL_FORMAT,
    ExperimentProtocol,
    protocol_product,
    read_protocol,
)
from mission_planner.ports.operation import object_schema
from mission_planner.ports.tasks import ScenarioTask
from mission_planner.storage.local_project_store import safe_path


def _check(planner):
    control = planner.control if callable(planner.control) else getattr(planner.control, "check", None)
    if control is not None:
        control()


def _freeze(task, protocol):
    definition = protocol.to_dict()
    for item in task.planner.project.get_items():
        if isinstance(item, DataProduct) and item.format_id == PROTOCOL_FORMAT:
            existing = read_protocol(task.planner.materialize(item))
            old = existing.to_dict()
            if (old["protocol_id"], old["revision"]) == (definition["protocol_id"], definition["revision"]):
                if existing.content_hash != protocol.content_hash:
                    raise PlannerError("EXPERIMENT_REVISION_CONFLICT", "Версия протокола уже заморожена; создайте следующую")
                return item
    return task.keep(protocol_product(protocol, provenance={"frozen_at_utc": datetime.now(UTC).isoformat(),
        "registration_scope": "project", "scientific_acceptance": "not_assessed"}))


class FreezeExperimentProtocol(ScenarioTask):
    """Зафиксировать гипотезу, входы, метрики, методы и бюджеты до запусков."""

    TASK = "freeze_experiment_protocol"
    PARAMETERS_SCHEMA = object_schema({'protocol': {'type': 'object'}}, required=('protocol',), error_code='EXPERIMENT_REQUEST_INVALID')
    RESULT_TYPES = (DataProduct,)
    RESULT_FORMATS = (PROTOCOL_FORMAT,)

    def run_missionproject(self, obj, attributes):
        if set(attributes) != {"protocol"}:
            raise PlannerError("EXPERIMENT_REQUEST_INVALID", "Передайте полный protocol")
        protocol = ExperimentProtocol.from_dict(attributes["protocol"])
        if protocol.to_dict()["revision"] != 1 or protocol.to_dict()["parent_protocol_hash"] is not None:
            raise PlannerError("EXPERIMENT_REVISION_INVALID", "Создание начинается с revision=1; изменения через revise_experiment_protocol")
        return _freeze(self, protocol)


class ReviseExperimentProtocol(ScenarioTask):
    """Сохранить новую версию протокола со ссылкой на неизменённую предыдущую."""

    TASK = "revise_experiment_protocol"
    PARAMETERS_SCHEMA = object_schema({'changes': {'type': 'object', 'minProperties': 1}}, required=('changes',), error_code='EXPERIMENT_REQUEST_INVALID')
    RESULT_TYPES = (DataProduct,)
    RESULT_FORMATS = (PROTOCOL_FORMAT,)
    INPUT_FORMATS: ClassVar = {"dataproduct": (PROTOCOL_FORMAT,)}

    def run_dataproduct(self, obj, attributes):
        if set(attributes) != {"changes"} or not isinstance(attributes["changes"], dict) or not attributes["changes"]:
            raise PlannerError("EXPERIMENT_REQUEST_INVALID", "Нужен непустой объект changes")
        protocol = read_protocol(self.planner.materialize(obj))
        return _freeze(self, protocol.revised(**attributes["changes"]))


class AnalyzeExperiment(ScenarioTask):
    """Сравнить явно выбранные сохранённые запуски; сохранить отказы и неполные пары."""

    TASK = "analyze_experiment"
    PARAMETERS_SCHEMA = object_schema({'run_names': {'type': 'array', 'minItems': 1,
        'items': {'type': 'string', 'minLength': 1}}}, required=('run_names',), error_code='EXPERIMENT_REQUEST_INVALID')
    RESULT_TYPES = (DataProduct,)
    RESULT_FORMATS = ('experiment-analysis-1.0',)
    INPUT_FORMATS: ClassVar = {"dataproduct": (PROTOCOL_FORMAT,)}

    def run_dataproduct(self, obj, attributes):
        names = attributes.get("run_names")
        if set(attributes) != {"run_names"} or not isinstance(names, list) or not names or any(not isinstance(name, str) or not name for name in names):
            raise PlannerError("EXPERIMENT_REQUEST_INVALID", "Укажите непустой список run_names")
        protocol = read_protocol(self.planner.materialize(obj))
        sources = []
        def records():
            for name in names:
                _check(self.planner)
                record = read_run(protocol, self.planner.materialize(self.planner.project.get_item(name)))
                sources.append({"name": name, "record_hash": record["record_hash"]})
                yield record
        report = compare_runs(protocol, records())
        _check(self.planner)
        return self.keep(analysis_product(report, protocol_name=obj.name, run_sources=sources))


class ExperimentAnalysisView(ScenarioTask):
    """Показать сохранённые оценки и ссылки; вычислений и сетевых запросов нет."""

    TASK = "experiment_analysis_view"
    PARAMETERS_SCHEMA = object_schema(error_code='EXPERIMENT_REQUEST_INVALID')
    RESULT_TYPES = (dict,)
    READ_ONLY = True
    INPUT_FORMATS: ClassVar = {"dataproduct": ("experiment-analysis-1.0",)}

    def run_dataproduct(self, obj, attributes):
        if attributes:
            raise PlannerError("EXPERIMENT_REQUEST_INVALID", "Просмотр не принимает параметры")
        return read_analysis(self.planner.materialize(obj))


class ExportExperiment(ScenarioTask):
    """Построить публикационные файлы из сохранённых оценок, не повторяя эксперимент."""

    TASK = "export_experiment"
    PARAMETERS_SCHEMA = object_schema(error_code='EXPERIMENT_REQUEST_INVALID')
    RESULT_TYPES = (DataProduct,)
    RESULT_FORMATS = ('experiment-export-1.0',)
    INPUT_FORMATS: ClassVar = {"dataproduct": ("experiment-analysis-1.0",)}

    def run_dataproduct(self, obj, attributes):
        if attributes:
            raise PlannerError("EXPERIMENT_REQUEST_INVALID", "Форматы экспорта закреплены в протоколе")
        report = read_analysis(self.planner.materialize(obj))
        protocol = read_protocol(self.planner.materialize(self.planner.project.get_item(report["protocol_name"])))
        if protocol.content_hash != report["protocol_hash"]:
            raise PlannerError("EXPERIMENT_RESULT_CHANGED", "Протокол отчёта изменился")
        store = self.planner.artifact_store
        if store is None:
            raise PlannerError("RUN_CONTEXT_REQUIRED", "Для экспорта нужен ProjectStore")
        root = store.project_path(self.planner.project.name)
        temporary_root = safe_path(root, "tmp")
        temporary_root.mkdir(exist_ok=True)
        initial_bytes = sum(path.stat().st_size for path in root.rglob("*") if path.is_file() and not path.is_symlink())
        # Staging files, zip and their CAS copies coexist until successful publication.
        staging_budget = max(0, (store.quota_bytes - initial_bytes) // 2)
        with TemporaryDirectory(prefix="experiment-export-", dir=temporary_root) as temporary:
            directory = Path(temporary) / "files"
            directory.mkdir()
            def check():
                _check(self.planner)
                size = sum(path.stat().st_size for path in Path(temporary).rglob("*") if path.is_file())
                if size > staging_budget:
                    raise PlannerError("QUOTA_EXCEEDED", "Недостаточно квоты для экспорта и его CAS-копии")
            def records():
                for source in report["run_sources"]:
                    check()
                    record = read_run(protocol, self.planner.materialize(self.planner.project.get_item(source["name"])))
                    if record["record_hash"] != source["record_hash"]:
                        raise PlannerError("EXPERIMENT_RESULT_CHANGED", "Источник сохранённой сводки изменился")
                    yield record
            manifest = export_saved(protocol.to_dict(), report, records(), directory, check=check)
            bundle = Path(temporary) / "publication.zip"
            archive_export(directory, bundle, check=check)
            check()
            artifacts = {path.name: store.put_artifact_file(self.planner.project.name, path, role="experiment-publication",
                media_type=mimetypes.guess_type(path.name)[0] or "application/octet-stream")
                for path in [*sorted(directory.iterdir()), bundle]}
        return self.keep(DataProduct(name="experiment-export", format_id="experiment-export-1.0", data=manifest,
            data_schema={"type": "object", "required": ["protocol_hash", "analysis_hash", "record_hashes", "files"]},
            artifacts=artifacts, provenance={"source_analysis": obj.name, "analysis_hash": report["analysis_hash"],
                                             "protocol_hash": protocol.content_hash}))


TASKS = (FreezeExperimentProtocol, ReviseExperimentProtocol, AnalyzeExperiment, ExperimentAnalysisView, ExportExperiment)
