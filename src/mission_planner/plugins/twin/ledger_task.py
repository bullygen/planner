"""Общий ScenarioTask потокового ledger: установленный twin выбирает модель."""

import json
import os
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from mission_planner.domain import DataProduct
from mission_planner.domain.plans import schedule_hash
from mission_planner.errors import PlannerError
from mission_planner.plugins.twin.resource_ledger import ledger_schema
from mission_planner.ports.operation import object_schema
from mission_planner.ports.tasks import ScenarioTask
from mission_planner.storage.local_project_store import json_bytes, safe_path


class EvaluateResourceLedger(ScenarioTask):
    """Оценить ресурсы по заявленной модели и сохранить полные потоки в CAS."""

    TASK = "evaluate_resource_ledger"
    PARAMETERS_SCHEMA = object_schema({'configuration': {'type': 'object'}}, error_code='RESOURCE_LEDGER_INVALID')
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
        root = store.project_path(self.planner.project.name)
        temporary_root = safe_path(root, "tmp")
        temporary_root.mkdir(exist_ok=True)
        initial_bytes = sum(path.stat().st_size for path in root.rglob("*") if path.is_file() and not path.is_symlink())
        # Временный файл и атомарная CAS-копия могут сосуществовать.
        staging_budget = max(0, (store.quota_bytes - initial_bytes) // 2)
        written = 0
        with TemporaryDirectory(prefix="resource-ledger-", dir=temporary_root) as directory:
            samples, violations = Path(directory) / "samples.jsonl", Path(directory) / "violations.jsonl"
            with samples.open("wb") as sample_file, violations.open("wb") as violation_file:
                def emit(stream, row):
                    nonlocal written
                    data = json_bytes(row) + b"\n"
                    written += len(data)
                    if written > staging_budget:
                        raise PlannerError("QUOTA_EXCEEDED", "Недостаточно квоты для потока ledger и его CAS-копии")
                    stream.write(data)
                control = (self.planner.control if callable(self.planner.control)
                           else getattr(self.planner.control, "check", None))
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
