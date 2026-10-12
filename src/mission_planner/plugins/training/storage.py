"""File-first dataset/model artifacts, streaming JSONL и content-addressed refs."""

import json
import os
import tempfile
from pathlib import Path

from mission_planner.domain import ArtifactRef
from mission_planner.errors import PlannerError
from mission_planner.storage.local_project_store import file_digest, iter_json_bytes, json_bytes, safe_path


def require_storage(planner):
    """Массовое обучение не хранит dataset в случайном cwd или hidden cache."""
    if planner.artifact_store is None or planner.run_directory is None:
        raise PlannerError("RUN_CONTEXT_REQUIRED", "Training требует ProjectStore и каталог durable run")
    planner.run_directory.mkdir(parents=True, exist_ok=True)


def publish_records(planner, role, records):
    """Один проход generator→JSONL→immutable blob с ограниченным потреблением RAM."""
    require_storage(planner)
    descriptor, name = tempfile.mkstemp(prefix=f"{role}-", suffix=".jsonl", dir=planner.run_directory)
    count = 0
    try:
        with os.fdopen(descriptor, "wb") as stream:
            for record in records:
                stream.write(json_bytes(record) + b"\n")
                count += 1
            stream.flush()
            os.fsync(stream.fileno())
        reference = planner.artifact_store.put_artifact_file(planner.project.name, name, role=role)
    finally:
        Path(name).unlink(missing_ok=True)
    return reference, count


def publish_json(planner, role, value):
    """Контракт/отчёт сохраняется потоком, без дополнительных полных str/bytes копий."""
    require_storage(planner)
    descriptor, name = tempfile.mkstemp(prefix="training-json-", suffix=".json", dir=planner.run_directory)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            for chunk in iter_json_bytes(value):
                stream.write(chunk)
            stream.flush()
            os.fsync(stream.fileno())
        return planner.artifact_store.put_artifact_file(planner.project.name, name, role=role, media_type="application/json")
    finally:
        Path(name).unlink(missing_ok=True)


def read_json(planner, reference):
    """Hash, размер и containment проверяет общее хранилище до разбора JSON."""
    if isinstance(reference, dict):
        reference = ArtifactRef.from_dict(reference)
    return json.loads(planner.artifact_store.read_artifact(planner.project.name, reference))


def iter_records(planner, reference):
    """Проверить большой blob потоковым hash и читать по одной JSONL записи."""
    if isinstance(reference, dict):
        reference = ArtifactRef.from_dict(reference)
    root = planner.artifact_store.project_path(planner.project.name)
    path = safe_path(root, reference.relative_path)
    if path.stat().st_size != reference.size_bytes or file_digest(path) != reference.sha256:
        raise PlannerError("ARTIFACT_CORRUPTED", "Dataset index изменён")
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            yield json.loads(line)


def by_role(entity, role):
    """Один опубликованный index каждой роли, без неоднозначного выбора latest."""
    values = [ref for ref in entity.artifacts if ref.role == role]
    if len(values) != 1:
        raise PlannerError("DATASET_ARTIFACT_MISSING", "Отсутствует однозначный dataset artifact", role=role)
    return values[0]
