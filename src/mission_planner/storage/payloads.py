"""Большие массивы MSB результата хранятся в content-addressed blobs, загружаются лениво."""

import json
import os
from pathlib import Path
import tempfile
from copy import deepcopy

from mission_planner.domain import ArtifactRef, Entity
from mission_planner.storage.local_project_store import iter_json_bytes

PAYLOAD_FIELDS = {
    "ScheduleCandidate": ("state_trace",), "TwinRunResult": ("telemetry",),
    "DynamicConstraintFeedback": ("resource_profiles",), "SyntheticDataset": ("arrays", "records"),
    "ScienceEvaluation": ("inference",), "EnsembleResult": ("samples",),
    "BenchmarkRun": ("records",),
}

from mission_planner.domain.content import content_fields, schema_fields


def externalize(entity, store, project_id, *, threshold_bytes=256 * 1024):
    """Перенести тяжёлые поля, включая вложенные результаты; сохранить только ArtifactRef."""
    if type(threshold_bytes) is not int or threshold_bytes < 0:
        raise ValueError("threshold_bytes должен быть неотрицательным целым")

    def publish(content, role):
        """Поток в project/tmp; исходный MSB payload не клонируется ради записи."""
        descriptor, filename = tempfile.mkstemp(prefix="payload-", dir=store.project_path(project_id) / "tmp")
        try:
            with os.fdopen(descriptor, "wb") as stream:
                for chunk in iter_json_bytes(content):
                    stream.write(chunk)
                size = stream.tell()
            if size >= threshold_bytes:
                return store.put_artifact_file(project_id, filename, role=role, media_type="application/json")
        finally:
            Path(filename).unlink(missing_ok=True)
        return None

    def visit(value):
        """Работаем с публичным сериализованным контрактом, не с MSB internals/cache."""
        if isinstance(value, list):
            return [visit(nested) for nested in value]
        if not isinstance(value, dict):
            return value
        fields = content_fields(value)
        structured = bool(fields)
        if not structured:
            fields = PAYLOAD_FIELDS.get(value.get("type"), ())
        # Даже cached to_dict может быть read-only: вход не изменяется.
        opaque = schema_fields(value)
        result = {key: deepcopy(nested) if key in opaque else visit(nested) for key, nested in value.items() if key not in fields}
        references = dict(result.get("payload_refs", {}))
        for field in fields:
            if field not in value:
                continue
            content = value[field]
            role = value.get("type", value.get("schema", "structured-data") if structured else "payload")
            reference = publish(content, f"{role}.{field}") if content else None
            if reference is not None:
                references[field] = reference.to_dict()
                result[field] = [] if isinstance(content, list) else {}
            else:
                result[field] = visit(content)
        if fields and (not structured or references):
            result["payload_refs"] = references
        return result

    # Единственная сериализация исходной graph. from_dict создаёт только её
    # облегчённую версию, вместо clone всей graph и повторного to_dict на поле.
    return type(entity).from_dict(visit(entity.to_dict()))


def hydrate(entity, store, project_id):
    """Загрузить только затребованный результат; проверять hash каждого blob перед inference."""
    result = entity.clone() if isinstance(entity, Entity) else deepcopy(entity)

    def visit(value):
        """Восстановить fields до рекурсивного обхода дочерних entities."""
        if isinstance(value, Entity):
            for field, reference in value.payload_refs.items():
                setattr(value, field, json.loads(store.read_artifact(project_id, reference)))
            value.payload_refs = {}
            opaque = schema_fields({"type": type(value).__name__})
            for key, nested in value.get().items():
                if key not in opaque:
                    visit(nested)
        elif isinstance(value, list):
            for nested in value:
                visit(nested)
        elif isinstance(value, dict):
            if content_fields(value):
                for field, reference in value.get("payload_refs", {}).items():
                    if field not in content_fields(value):
                        raise ValueError("Неизвестное внешнее поле структурированного payload")
                    if isinstance(reference, dict):
                        reference = ArtifactRef.from_dict(reference)
                    value[field] = json.loads(store.read_artifact(project_id, reference))
                value.pop("payload_refs", None)
            opaque = schema_fields(value)
            for key, nested in value.items():
                if key not in opaque:
                    visit(nested)

    visit(result)
    return result
