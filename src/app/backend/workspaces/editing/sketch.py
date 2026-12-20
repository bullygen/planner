"""Private, incomplete drawings use the same Python authoring files as a complete experiment."""

import ast
from pprint import pformat
from functools import cache

from aps_app.projects.code.managed import parse as parse_literal, source_hash
from aps_app.projects.code.physical_sources import board_source, model_rows
from aps_app.projects.code.project_source import ProjectSource, patch_parsed, read_project
from planner.errors import PlannerError
from planner.world_source import render_world, read_world_source, refresh_world_source


def files_for_sketch(world, graph, bindings, positions, world_positions, revision, get):
    if (
        not isinstance(world, dict)
        or not isinstance(world.get("name"), str)
        or not isinstance(world.get("data"), dict)
        or not isinstance(graph, dict)
        or graph.get("type") != "PipelineDefinition"
        or not isinstance(bindings, dict)
        or not all(isinstance(alias, str) and isinstance(name, str) for alias, name in bindings.items())
        or not isinstance(positions, dict)
        or not isinstance(world_positions, dict)
    ):
        raise PlannerError("BOARD_SKETCH_INVALID", "Укажите мир, граф и его именованные входы")
    resolved = {key: value or (world["name"] if key == "world" else key) for key, value in bindings.items()}
    get = cache(get)
    models = model_rows(world, get, partial=True)

    def available(name):
        return world if name == world["name"] else get(name)

    # Drawn objects can have no model yet. The builder reads their physical declarations individually.
    occupied = () if resolved.get("world") == world["name"] else ("world.py",)
    program = board_source(graph, resolved, read_input=available, partial=True, occupied=occupied)
    context = {
        "revision": revision,
        "world_header": {key: value for key, value in world.items() if key != "data"},
        "model_names": list(models),
        "bindings": bindings,
        "resolved": resolved,
        "positions": positions,
        "world_positions": world_positions,
    }
    stem = None
    if isinstance(program, ProjectSource):
        result = dict(program.files)
        worlds = program.manifest.get("physical_worlds", {})
        stem = next((path for alias, path in worlds.items() if resolved[alias] == world["name"]), None)
    else:
        result = {"main.py": program.text}
    if stem is None:
        # The drawing is not connected to the program yet.
        stem = "world"
        physical = render_world(world, models, explicit_models=True, partial=True)
        result["world.py"] = physical["source_text"]
    context["stem"] = stem
    context["generated_program"] = source_hash(result["main.py"])
    result["board.py"] = "BOARD = " + pformat(context, sort_dicts=False, width=100) + "\n"
    return {"sketch/" + name: text for name, text in result.items()}


def sketch_context(files):
    """Read layout data as literals. Never run a user's working copy."""
    statements = ast.parse(files["board.py"]).body
    if (len(statements) != 1 or not isinstance(statements[0], ast.Assign)
            or len(statements[0].targets) != 1 or not isinstance(statements[0].targets[0], ast.Name)
            or statements[0].targets[0].id != "BOARD"):
        raise PlannerError("BOARD_SKETCH_INVALID", "Проверьте описание BOARD в эскизе")
    context = ast.literal_eval(statements[0].value)
    if not isinstance(context, dict):
        raise PlannerError("BOARD_SKETCH_INVALID", "В BOARD нужен словарь параметров эскиза")
    # Only main.py can declare an executable project.
    context.pop("manifest", None)
    return context


def read_files(files, context, get):
    stem = context["stem"]
    # Partial drawings may omit the epoch, pose, and native endpoint. Strict validation runs when the world is saved.
    base = {**context["world_header"], "data": {}}
    models = {name: item for name in context["model_names"] if (item := get(name)) is not None}
    edited = read_world_source(files[stem + ".py"], base, models, partial=True, templates=files)
    if parsed := read_project(files.keys() - {"board.py"}, files.__getitem__):
        entity = parsed.entity
        bindings = {
            key: context["bindings"].get(key, "") if context["resolved"].get(key) == name else name
            for key, name in parsed.bindings.items()
        }
    else:
        entity = parse_literal(files["main.py"]).entity
        bindings = context["bindings"]
    return {
        **edited,
        "graph": entity,
        "bindings": bindings,
        "positions": context["positions"],
        "world_positions": context["world_positions"],
        "revision": context["revision"],
    }


def preserve_edits(previous, changes):
    """Update the managed regions, preserving other code, comments and user-owned sketch files."""
    if not previous:
        return
    if "sketch/board.py" not in previous:
        raise PlannerError("WORKSPACE_CONFLICT", "В рабочей области уже есть личная папка sketch")
    original = {name.removeprefix("sketch/"): text for name, text in previous.items()}
    target = {name.removeprefix("sketch/"): text for name, text in changes.items()}
    old, new = sketch_context(original), sketch_context(target)
    world = new["stem"] + ".py"
    if world == old["stem"] + ".py":
        path = "sketch/" + world
        changes[path] = refresh_world_source(previous[path], changes[path])
    before = previous["sketch/main.py"]
    if source_hash(before) == old.get("generated_program"):
        return
    parsed = read_project(original, original.__getitem__)
    graph = read_project(target, target.__getitem__)
    if parsed and graph:
        if old["resolved"].keys() != new["resolved"].keys():
            raise PlannerError(
                "WORKSPACE_CONFLICT",
                "Состав входов изменился. Сохраните имеющийся Python эскиза перед заменой.",
            )
        merged = patch_parsed(parsed, graph.entity, bindings=graph.bindings)
        changes["sketch/main.py"] = merged.files["main.py"]
    elif not parsed and not graph:
        from aps_app.projects.code.managed import patch

        changes["sketch/main.py"] = patch(before, parse_literal(changes["sketch/main.py"]).entity).text
    elif before != changes["sketch/main.py"]:
        raise PlannerError(
            "WORKSPACE_CONFLICT",
            "Форма программы изменилась. Сохраните имеющийся Python эскиза перед заменой.",
        )
