"""Individually selectable instruments, native inputs, observing requests and operation settings."""

import json
from functools import lru_cache

from sqlalchemy import insert, select

from aps_app.db.schema import project_inputs
from aps_app.projects.access import require
from aps_app.projects.inputs.examples import EXAMPLES, VARIANTS, input_files, load, variant
from planner.domain.jobs import artifact_references
from planner.errors import PlannerError
from planner.workflow import arguments

COLLECTIONS = {
    "components",
    "model_bindings",
    "mounts",
    "connections",
    "observations",
    "transfers",
    "constraints",
    "state_conditions",
}


PROFILE_IDS = EXAMPLES.keys() | VARIANTS.keys()


def _collection(key):
    if not isinstance(key, str) or key not in PROFILE_IDS:
        raise PlannerError("INPUT_COLLECTION_UNKNOWN", "Выберите доступную коллекцию инструментов")
    base = key.partition('-')[0]
    _, snapshot, program = load(base)
    project = snapshot['project'] if key == base else variant(key)
    return project['items'], snapshot['files'], program


@lru_cache(maxsize=len(PROFILE_IDS) + 1)
def profiles(collection):
    if collection == "analysis":
        import ast
        from aps_app.adapters.reference.book import ReferenceBook

        book = ReferenceBook()
        scripts = []
        for key, (title, filename) in EXAMPLES.items():
            path = 'tutorials/scenarios/' + filename.rpartition('/')[0] + '/variants.py'
            if path in book.entries:
                text = book.content(path)
                comparison = any(isinstance(fn, ast.FunctionDef) and fn.name == 'compare'
                                 for fn in ast.parse(text).body)
                scripts.append({'kind': 'analysis', 'name': 'variants.py', 'example': key,
                                'label': title, 'value': text, 'compare': comparison})
        return scripts
    items, _, program = _collection(collection)
    from planner.world_source import goal_model

    result = []
    for name, item in items.items():
        if item.get("format_id") != "experiment-system-1.0":
            result.append({"kind": "input", "name": name, "label": item.get("title") or name, "value": item})
            continue
        native = {b["input_ref"]: items[b["input_ref"]] for b in item["data"].get("model_bindings", [])}
        for key, value in item["data"].items():
            if key == "schema_version":
                continue
            if key not in COLLECTIONS:
                result.append(
                    {
                        "kind": "settings",
                        "world": name,
                        "name": key,
                        "label": key,
                        "value": value,
                        "uses_files": bool(list(artifact_references(value))),
                    }
                )
                continue
            for index, row in enumerate(value):
                identity = row.get("id", str(index))
                label = (
                    row.get("title")
                    or row.get("name")
                    or row.get("id")
                    or ", ".join(
                        str(row[k])
                        for k in ("component_id", "input_ref", "object_id", "instrument_id", "carrier_id")
                        if k in row
                    )
                    or identity
                )
                entry = {"kind": key, "world": name, "name": identity, "label": str(label), "value": row}
                if key == "observations" and (model := goal_model(row, native)) is not None:
                    entry["goal_model"] = model
                if list(artifact_references(row)):
                    entry["uses_files"] = True
                result.append(entry)
    for key, step in program["entity"]["steps"].items():
        values = {
            k: v
            for k, v in arguments(step).items()
            if k != "task" and not (isinstance(v, str) and v.startswith("@"))
        }
        if values:
            result.append(
                {
                    "kind": "operation",
                    "name": key,
                    "operation": step["operation"],
                    "task": arguments(step).get("task"),
                    "label": key,
                    "value": values,
                }
            )
    return result


def profile_inputs(spec, entity):
    """Attach the shipped input data consumed by this individual profile in the same project transaction."""
    if isinstance(spec, dict) and set(spec) == {"world_collections"}:
        collections = spec["world_collections"]
        if (
            entity.get("format_id") != "experiment-system-1.0"
            or not isinstance(collections, list)
            or len(collections) > len(PROFILE_IDS)
        ):
            raise PlannerError("INPUT_COLLECTION_UNKNOWN", "Выберите коллекцию исходных данных установки")
        used = {ref.sha256 for ref in artifact_references(entity)}
        entries = {}
        for collection in collections:
            _, files, _ = _collection(collection)
            entries.update({key: v for key, v in files.items() if v["sha256"] in used})
        return entity, entries
    if (
        not isinstance(spec, dict)
        or set(spec) != {"collection", "name"}
        or not isinstance(spec["name"], str)
    ):
        raise PlannerError("LIBRARY_INPUT_TYPE", "Выберите физический вход из библиотеки")
    items, files, _ = _collection(spec["collection"])
    original = items.get(spec["name"])
    if (
        not original
        or original["type"] != entity["type"]
        or original.get("format_id") == "experiment-system-1.0"
    ):
        raise PlannerError("LIBRARY_INPUT_TYPE", "Выберите модель или данные нужного типа")
    used = {ref.sha256 for ref in artifact_references(entity)}
    allowed = {ref.sha256 for ref in artifact_references(original)}
    if not used.issubset(allowed):
        raise PlannerError("INPUT_UPLOAD_REQUIRED", "Новый файл загрузите во входы проекта")
    entries = {k: v for k, v in files.items() if v["sha256"] in used}
    return original, entries


def pin_profile_files(service, connection, project, actor, access, entries):
    if not entries:
        return
    require(access, "edit", path="")
    for path, ref in input_files(service.store.root, {"files": entries}):
        exists = connection.execute(
            select(project_inputs.c.sha256).where(
                project_inputs.c.project_id == project, project_inputs.c.sha256 == ref.sha256
            )
        ).first()
        if not exists:
            service.store.put_artifact_file(
                project, path, role=ref.role, media_type=ref.media_type, expected_reference=ref
            )
            connection.execute(
                insert(project_inputs).values(
                    project_id=project,
                    sha256=ref.sha256,
                    filename=path.name,
                    reference=json.dumps(ref.to_dict()),
                    created_by=actor,
                )
            )
