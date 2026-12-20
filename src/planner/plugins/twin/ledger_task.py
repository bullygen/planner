"""Общий ProjectTask потокового ledger: установленный twin выбирает модель."""

import os
from copy import deepcopy

from jsonschema import Draft202012Validator

from planner.domain import DataProduct, ScheduleCandidate

from planner.ports.schema import validate_science_data
from planner.domain.plans import schedule_hash
from planner.errors import PlannerError
from planner.plugins.twin.resource_ledger import LEDGER_FORMAT, ledger_schema
from planner.ports.operation import object_schema
from planner.ports.tasks import project_task
from planner.storage.local_project_store import artifact_staging, json_bytes


@project_task("evaluate_resource_ledger", (ScheduleCandidate,), (DataProduct,),
    parameters_schema=object_schema({'configuration': {'type': 'object'}}, error_code='1032_RESOURCE_LEDGER_INVALID'),
    result_formats=(LEDGER_FORMAT,))
def EvaluateResourceLedger(context, obj, attributes):
    """Оценить ресурсы по заявленной модели и сохранить полные потоки в CAS."""
    # configuration передаётся фабрике ledger доверенного twin, не исполняется как код.
    obj = context.planner.materialize(obj)
    twin = context.planner.registry.resolve("twin", obj.snapshot)
    factory = getattr(twin, "resource_ledger", None)
    if not callable(factory):
        raise PlannerError("RESOURCE_LEDGER_NOT_AVAILABLE", "Выбранный twin не предоставляет resource ledger")
    try:
        ledger = factory(**attributes.get("configuration", {}))
    except TypeError as error:
        raise PlannerError("RESOURCE_LEDGER_INVALID", "Неизвестная настройка ledger") from error
    store = context.planner.artifact_store
    if store is None:
        raise PlannerError("RUN_CONTEXT_REQUIRED", "Потоковый отчёт требует ProjectStore")
    with artifact_staging(store, context.planner.project.name, "resource-ledger-") as (directory, staging_budget):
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
            control = context.planner.engine_context.check if context.planner.control is not None else None
            report = ledger.evaluate(obj, sample_sink=lambda row: emit(sample_file, row),
                violation_sink=lambda row: emit(violation_file, row), control_check=control)
            for stream in (sample_file, violation_file):
                stream.flush()
                os.fsync(stream.fileno())
        schema = ledger_schema()
        validate_science_data(report, Draft202012Validator(schema), code="RESOURCE_LEDGER_INVALID",
            invalid_json="В отчёте нужны конечные JSON данные", invalid_schema="Отчёт не соответствует схеме ledger")
        product = DataProduct(name="resource-ledger", format_id=LEDGER_FORMAT,
            data=report, data_schema=schema, provenance={
                "source_schedule": obj.name, "source_schedule_hash": schedule_hash(obj),
                "model": twin.spec.to_dict(), "configuration": deepcopy(attributes.get("configuration", {})),
                "required_schedule_check": True, "required_dynamics_check": True,
                "measurement_source": "declared_resource_model"})
        if control is not None:
            control()
        artifacts = {"samples": store.put_artifact_file(context.planner.project.name, samples, role="resource-samples"),
                     "violations": store.put_artifact_file(context.planner.project.name, violations, role="resource-violations")}
    product.artifacts = artifacts
    return context.keep(product)
