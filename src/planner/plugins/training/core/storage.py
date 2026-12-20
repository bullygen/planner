"""File-first dataset/model artifacts, streaming JSONL и content-addressed refs."""

import json
import os
import tempfile
from contextlib import closing, contextmanager
from pathlib import Path

from planner.domain import ArtifactRef, TeacherPlans
from planner.errors import PlannerError
from planner.storage.local_project_store import file_digest, iter_json_bytes, json_bytes, safe_path


def require_storage(planner):
    """Массовое обучение не хранит dataset в случайном cwd или hidden cache."""
    if planner.artifact_store is None or planner.run_directory is None:
        raise PlannerError("RUN_CONTEXT_REQUIRED", "Training требует ProjectStore и каталог durable run")
    planner.run_directory.mkdir(parents=True, exist_ok=True)


@contextmanager
def temporary_database(directory, prefix):
    """Индекс одной стадии. Закрыть соединение до удаления базы и её журналов."""
    import sqlite3
    with tempfile.TemporaryDirectory(prefix=prefix, dir=directory) as folder:
        with closing(sqlite3.connect(Path(folder) / 'index.sqlite')) as database:
            yield database


def _publish(planner, role, chunks, prefix, suffix, **options):
    """Потоковая запись, синхронизация и публикация только полного файла."""
    require_storage(planner)
    with tempfile.NamedTemporaryFile(prefix=prefix, suffix=suffix, dir=planner.run_directory, delete_on_close=False) as stream:
        count = 0
        for count, chunk in enumerate(chunks, 1):
            stream.write(chunk)
        stream.flush()
        os.fsync(stream.fileno())
        stream.close()
        return planner.artifact_store.put_artifact_file(planner.project.name, stream.name, role=role, **options), count


def publish_records(planner, role, records):
    """Каждая запись даёт ровно одну строку JSONL."""
    chunks = (json_bytes(record) + b"\n" for record in records)
    return _publish(planner, role, chunks, f'{role}-', '.jsonl')


def publish_json(planner, role, value):
    """Сохранить объект без дополнительных полных str/bytes копий."""
    reference, _ = _publish(planner, role, iter_json_bytes(value), 'training-json-', '.json', media_type='application/json')
    return reference


def publish_plans(planner, name, records, instances_ref, configuration, provenance=None):
    """Счётчики стадии окончательны после чтения последнего плана."""
    reference, count = publish_records(planner, 'plans-index', records)
    return TeacherPlans(name=name, instances_ref=instances_ref, artifacts=[reference],
                        configuration=configuration, provenance={'plan_count': count, **(provenance or {})})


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
