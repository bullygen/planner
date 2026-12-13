"""Общий ScenarioTask потокового ledger: установленный twin выбирает модель."""

import json
import os
from copy import deepcopy

from planner.domain import DataProduct
from planner.domain.plans import schedule_hash
from planner.errors import PlannerError
from planner.plugins.twin.resource_ledger import ledger_schema
from planner.ports.operation import object_schema
from planner.ports.tasks import ScenarioTask
from planner.storage.local_project_store import artifact_staging, json_bytes


class EvaluateResourceLedger(ScenarioTask):
    """Оценить ресурсы по заявленной модели и сохранить полные потоки в CAS."""

    TASK = "evaluate_resource_ledger"
    PARAMETERS_SCHEMA = object_schema({'configuration': {'type': 'object'}}, error_code='1032_RESOURCE_LEDGER_INVALID')
    RESULT_TYPES = (DataProduct,)
    RESULT_FORMATS = ('resource-ledger-result-1.0',)

    def run_schedulecandidate(self, obj, attributes):
        """configuration передаётся фабрике ledger доверенного twin, не исполняется как код."""
        if set(attributes) - {"configuration"} or not isinstance(attributes.get("configuration", {}), dict):
            raise PlannerError("RESOURCE_LEDGER_INVALID", "Нужен объект configuration")
        obj = self.planner.materialize(obj)
        twin = self.engine("twin", obj.scenario)
        factory = getattr(twin, "resource_ledger", None)
        if not callable(factory):
            raise PlannerError("RESOURCE_LEDGER_NOT_AVAILABLE", "Выбранный twin не предоставляет resource ledger")
        try:
            ledger = factory(**attributes.get("configuration", {}))
        except TypeError as error:
            raise PlannerError("RESOURCE_LEDGER_INVALID", "Неизвестная настройка ledger") from error
        store = self.planner.artifact_store
        if store is None:
            raise PlannerError("RUN_CONTEXT_REQUIRED", "Потоковый отчёт требует ProjectStore")
        with artifact_staging(store, self.planner.project.name, "resource-ledger-") as (directory, staging_budget):
            samples, violations = directory / "samples.jsonl", directory / "violations.jsonl"
            with samples.open("wb") as sample_file, violations.open("wb") as violation_file:
                written = 0
                def emit(stream, row):
                    nonlocal written
                    data = json_bytes(row) + b"\n"
                    written += len(data)
                    if written > staging_budget:
                        raise PlannerError("QUOTA_EXCEEDED", "Недостаточно квоты для потока ledger и его CAS-копии")
                    stream.write(data)
                control = self.planner.engine_context.check if self.planner.control is not None else None
                report = ledger.evaluate(obj, sample_sink=lambda row: emit(sample_file, row),
                    violation_sink=lambda row: emit(violation_file, row), control_check=control)
                for stream in (sample_file, violation_file):
                    stream.flush()
                    os.fsync(stream.fileno())
            value = report.to_dict()
            json.dumps(value, allow_nan=False)
            product = DataProduct(name="resource-ledger", format_id="resource-ledger-result-1.0",
                data=value, data_schema=ledger_schema(), provenance={
                    "source_schedule": obj.name, "source_schedule_hash": schedule_hash(obj),
                    "model": twin.spec.to_dict(), "configuration": deepcopy(attributes.get("configuration", {})),
                    "required_schedule_check": True, "required_dynamics_check": True,
                    "measurement_source": "declared_resource_model"})
            if control is not None:
                control()
            artifacts = {"samples": store.put_artifact_file(self.planner.project.name, samples, role="resource-samples"),
                         "violations": store.put_artifact_file(self.planner.project.name, violations, role="resource-violations")}
        product.artifacts = artifacts
        return self.keep(product)
