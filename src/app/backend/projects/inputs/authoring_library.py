"""Individually selectable instruments, native inputs, observing requests and operation settings."""

import json
from functools import lru_cache

from sqlalchemy import insert, select

from aps_app.db.schema import project_inputs
from aps_app.projects.access import require
from aps_app.projects.inputs.scenarios import SCENARIOS, input_files, load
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


@lru_cache(maxsize=len(SCENARIOS) + 1)
def profiles(collection):
    if collection == "analysis":
        from aps_app.adapters.reference.book import ReferenceBook
        from aps_app.projects.code.embedded import declaration
        from aps_app.projects.code.project_source import analysis_script, symbol

        book = ReferenceBook()
        scripts = []
        for title, filename in SCENARIOS.values():
            mod, _, _, desc = declaration(book.content("tutorials/scenarios/" + filename))
            if section := desc["sections"].get("analysis"):
                _, name = symbol(section["symbol"])
                scripts.append({"kind": "analysis", "name": name + ".py", "label": title,
                                "value": analysis_script(mod, name)})
        return scripts
    if collection not in SCENARIOS:
        raise PlannerError("INPUT_INVALID", "Выберите доступную коллекцию инструментов")
    _, snapshot, program = load(collection)
    from planner.world_source import observations

    result = []
    items = snapshot["project"]["items"]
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
                if key == "observations":
                    method, fields = next(observations([row], native))
                    if method == "observe_goals":
                        entry["goal_model"] = fields["model_name"]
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
            or len(collections) > len(SCENARIOS)
            or not all(isinstance(v, str) and v in SCENARIOS for v in collections)
        ):
            raise PlannerError("INPUT_INVALID", "Выберите коллекцию исходных данных установки")
        used = {ref.sha256 for ref in artifact_references(entity)}
        entries = {}
        for collection in collections:
            _, snapshot, _ = load(collection)
            entries.update({key: v for key, v in snapshot["files"].items() if v["sha256"] in used})
        return entity, entries
    if (
        not isinstance(spec, dict)
        or set(spec) != {"collection", "name"}
        or not isinstance(spec["name"], str)
        or not isinstance(spec["collection"], str)
        or spec["collection"] not in SCENARIOS
    ):
        raise PlannerError("INPUT_INVALID", "Выберите физический вход из библиотеки")
    _, snapshot, _ = load(spec["collection"])
    original = snapshot["project"]["items"].get(spec["name"])
    if (
        not original
        or original["type"] != entity["type"]
        or original.get("format_id") == "experiment-system-1.0"
    ):
        raise PlannerError("INPUT_INVALID", "Выберите модель или данные нужного типа")
    used = {ref.sha256 for ref in artifact_references(entity)}
    allowed = {ref.sha256 for ref in artifact_references(original)}
    if not used.issubset(allowed):
        raise PlannerError("INPUT_INVALID", "Новый файл загрузите во входы проекта")
    entries = {k: v for k, v in snapshot["files"].items() if v["sha256"] in used}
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
