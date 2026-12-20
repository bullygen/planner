"""Большие массивы MSB результата хранятся в content-addressed blobs, загружаются лениво."""

import json
import hashlib
import os
from pathlib import Path
import tempfile
from copy import deepcopy
from contextlib import contextmanager

from planner.domain import ArtifactRef, Entity
from planner.errors import PlannerError
from planner.storage.local_project_store import artifact_reference, iter_json_bytes, project_tmp

PAYLOAD_FIELDS = {
    "ScheduleCandidate": ("state_trace",), "TwinRunResult": ("telemetry",),
    "DynamicConstraintFeedback": ("resource_profiles",), "SyntheticDataset": ("arrays", "records"),
    "ScienceEvaluation": ("inference",), "EnsembleResult": ("samples",),
    "BenchmarkRun": ("records",),
    'SimulatorRequestEnvelope': ('payload', 'options'), 'SimulatorResultEnvelope': ('final_state',),
}

from planner.domain.content import content_fields, schema_fields


def externalize(entity, store, project_id, *, threshold_bytes=256 * 1024):
    """Перенести тяжёлые поля, включая вложенные результаты; сохранить только ArtifactRef."""
    with staged_externalize(entity, store, project_id, threshold_bytes=threshold_bytes) as (stored, publish):
        publish()
        return stored


@contextmanager
def staged_externalize(entity, store, project_id, *, threshold_bytes=256 * 1024):
    """Prepare immutable references, validate at the caller, then publish the exact staged bytes.

    Temporary files belong to this context. Rejected output never publishes a
    CAS blob or forces a second copy of a large in-memory payload.
    """
    if type(threshold_bytes) is not int or threshold_bytes < 0:
        raise PlannerError("PAYLOAD_THRESHOLD_INVALID", "threshold_bytes должен быть неотрицательным целым")
    staged = []

    def publish(content, role):
        """Поток в project/tmp; исходный MSB payload не клонируется ради записи."""
        descriptor, filename = tempfile.mkstemp(prefix="payload-", dir=project_tmp(store.project_path(project_id)))
        retained = False
        try:
            with os.fdopen(descriptor, "wb") as stream:
                identity = hashlib.sha256()
                for chunk in iter_json_bytes(content):
                    stream.write(chunk)
                    identity.update(chunk)
                size = stream.tell()
            if size >= threshold_bytes:
                reference = artifact_reference(identity.hexdigest(), size, role=role)
                staged.append((Path(filename), reference))
                retained = True
                return reference
        finally:
            if not retained:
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
                result[field] = deepcopy(content) if field in opaque else visit(content)
        if fields and (not structured or references):
            result["payload_refs"] = references
        return result

    # Единственная сериализация исходной graph. from_dict создаёт только её
    # облегчённую версию, вместо clone всей graph и повторного to_dict на поле.
    def commit():
        """Publish only bytes matching the references already checked by the caller."""
        for filename, reference in staged:
            store.put_artifact_file(project_id, filename, role=reference.role,
                                    media_type=reference.media_type, expected_reference=reference)

    try:
        yield type(entity).from_dict(visit(entity.to_dict())), commit
    finally:
        for filename, _ in staged:
            filename.unlink(missing_ok=True)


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
            if fields := content_fields(value):
                for field, reference in value.get("payload_refs", {}).items():
                    if field not in fields:
                        raise PlannerError("PAYLOAD_DECLARATION_INVALID", "Неизвестное внешнее поле структурированного payload")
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
