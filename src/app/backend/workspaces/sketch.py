"""Private, incomplete drawings use the same Python authoring files as a complete experiment."""

import json
from copy import deepcopy

from aps_app.code.managed import generate, parse as parse_literal, source_hash
from aps_app.code.physical_sources import canonical_program
from aps_app.code.project_source import board_program, parse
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
        raise PlannerError("INPUT_INVALID", "Укажите мир, граф и его именованные входы")
    resolved = {key: value or (world["name"] if key == "world" else key) for key, value in bindings.items()}
    models = {}
    for binding in world["data"].get("model_bindings", []):
        name = binding.get("input_ref") if isinstance(binding, dict) else None
        if name and (item := get(name)) is not None:
            models[name] = item
    try:
        # Drawn objects can have no model yet. The builder reads their physical declarations individually.
        program = (
            board_program(graph, resolved).document() if graph.get("steps") else generate(graph).document()
        )
    except PlannerError as error:
        if error.code not in {
            "1287_SOURCE_ORDER_UNSUPPORTED",
            "1296_SOURCE_REFERENCE_UNSUPPORTED",
            "1298_SOURCE_ROUNDTRIP",
            "0947_PROJECT_SOURCE_INVALID",
        }:
            raise
        program = generate(graph).document()
    context = {
        "revision": revision,
        "world_header": {key: value for key, value in world.items() if key != "data"},
        "model_names": list(models),
        "bindings": bindings,
        "resolved": resolved,
        "positions": positions,
        "world_positions": world_positions,
    }
    result = {}
    if program["format_id"] == "aps-project-source-2.0":
        # One world on the drawing board can be incomplete. Other ports can already refer to accepted worlds.
        # Do not expand an unselected port into a second draft or require an unpublished entity.
        def available(name):
            if name == world["name"]:
                sketch = deepcopy(world)
                sketch["data"]["model_bindings"] = [
                    r for r in sketch["data"].get("model_bindings", []) if r.get("input_ref") in models
                ]
                return sketch
            return get(name)

        program = canonical_program(program, available, board_snapshot="physical_inputs.json", partial=True)
        result.update(program["files"])
        context["manifest"] = program["manifest"]
    else:
        result["main.py"] = program["source_text"]
    main_stem = next(
        (
            stem
            for alias, stem in context.get("manifest", {}).get("physical_worlds", {}).items()
            if resolved[alias] == world["name"]
        ),
        "world",
    )
    context["stem"] = main_stem
    physical = render_world(
        world, models, explicit_models=True, input_file=main_stem + "_inputs.json", partial=True
    )
    data = physical["physical_inputs"]
    if main_stem + "_inputs.json" in result:
        extras = json.loads(result[main_stem + "_inputs.json"]).get("project_inputs")
        if extras:
            data["project_inputs"] = extras
    context["generated_program"] = source_hash(result["main.py"])
    result.update(
        {
            main_stem + ".py": physical["source_text"],
            main_stem + "_inputs.json": json.dumps(data, ensure_ascii=False, indent=2),
            "board.json": json.dumps(context, ensure_ascii=False),
        }
    )
    return {"sketch/" + name: text for name, text in result.items()}


def read_files(files, get):
    context = json.loads(files["board.json"])
    stem = context["stem"]
    inputs = json.loads(files[stem + "_inputs.json"])
    # Partial drawings may omit the epoch, pose, and native endpoint. Strict validation runs when the world is saved.
    base = {**context["world_header"], "data": {}}
    models = {name: item for name in context["model_names"] if (item := get(name)) is not None}
    edited = read_world_source(files[stem + ".py"], base, models, physical_inputs=inputs, partial=True)
    if "manifest" in context:
        parsed = parse(context["manifest"], {name: files[name] for name in files if name != "board.json"})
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
    if "sketch/board.json" not in previous:
        raise PlannerError("WORKSPACE_CONFLICT", "В рабочей области уже есть личная папка sketch")
    old = json.loads(previous["sketch/board.json"])
    new = json.loads(changes["sketch/board.json"])
    world = new["stem"] + ".py"
    if world == old["stem"] + ".py":
        path = "sketch/" + world
        changes[path] = refresh_world_source(previous[path], changes[path])
    before = previous["sketch/main.py"]
    if source_hash(before) == old.get("generated_program"):
        return
    if old.get("manifest") and new.get("manifest"):
        from aps_app.code.project_source import patch, source_paths

        desc = old["manifest"]
        if old["resolved"].keys() != new["resolved"].keys():
            raise PlannerError(
                "WORKSPACE_CONFLICT",
                "Состав входов изменился. Сохраните имеющийся Python эскиза перед заменой.",
            )
        original = {name: previous["sketch/" + name] for name in source_paths(desc)}
        target = {name: changes["sketch/" + name] for name in source_paths(new["manifest"])}
        graph = parse(new["manifest"], target)
        merged = patch(desc, original, graph.entity, bindings=graph.bindings)
        changes["sketch/main.py"] = merged.files["main.py"]
    elif not old.get("manifest") and not new.get("manifest"):
        from aps_app.code.managed import patch

        changes["sketch/main.py"] = patch(before, parse_literal(changes["sketch/main.py"]).entity).text
    elif before != changes["sketch/main.py"]:
        raise PlannerError(
            "WORKSPACE_CONFLICT",
            "Форма программы изменилась. Сохраните имеющийся Python эскиза перед заменой.",
        )
