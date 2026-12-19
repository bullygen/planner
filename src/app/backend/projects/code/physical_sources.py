"""Publish editable, executable worlds alongside the MissionPlanner program."""

import ast
from copy import deepcopy
from functools import cache
import json

from aps_app.projects.code.managed import generate
from aps_app.projects.code.project_source import analysis_script, bind_inputs, fail, finish, generate_calculation, parse, symbol
from aps_app.workspaces.source.git import text_file
from planner.errors import PlannerError
from planner.world_source import (edited_models, read_world_source, refresh_world_source, render_world,
                                  rename_references, selected_files, shared_telescope)

IMPORT = "from planner.world_source import project_worlds\n"
WORLD_INPUT_ERRORS = (ValueError, TypeError, SyntaxError, KeyError, IndexError, AttributeError, RecursionError)


def preserve_json_numbers(original, edited, *, physical_models=False):
    """Keep number types lost in browser JSON. Model quantities also keep their type after edits."""
    model_quantities = physical_models or isinstance(original, dict) and (
        original.get('type') == 'ExperimentIntent' or original.get('format_id') == 'experiment-system-1.0'
    )
    return _restore_numbers(original, edited, model_quantities)


def _restore_numbers(original, edited, model_quantities):
    if type(original) in (int, float) and type(edited) in (int, float):
        if original == edited:
            return original
        if model_quantities and type(original) is float and type(edited) is int and abs(edited) <= 2**53:
            return float(edited)
        if type(original) is int and abs(original) > 2**53 - 1:
            try:
                if float(original) == edited:
                    return original
            except OverflowError:
                pass
        return edited
    if isinstance(original, dict) and isinstance(edited, dict):
        return {key: _restore_numbers(original[key], value, model_quantities) if key in original else value
                for key, value in edited.items()}
    if isinstance(original, list) and isinstance(edited, list):
        for key in ('id', 'parameter_id'):
            if not all(isinstance(row, dict) and isinstance(row.get(key), str) for row in original + edited):
                continue
            by_id = {row[key]: row for row in original}
            if len(by_id) == len(original) and len({row[key] for row in edited}) == len(edited):
                return [_restore_numbers(by_id[row[key]], row, model_quantities) if row[key] in by_id else row
                        for row in edited]
        if len(original) == len(edited):
            return [_restore_numbers(a, b, model_quantities) for a, b in zip(original, edited)]
    return edited


def _world_paths(names):
    return [stem + ".py" for stem in sorted(names)]


def _builder_marker(names):
    files = ", ".join(map(repr, _world_paths(names)))
    return IMPORT + f"@project_worlds(__file__, {files})\n"


def _world_decorators(fn):
    return [d for d in fn.decorator_list
            if isinstance(d, ast.Call) and isinstance(d.func, ast.Name) and d.func.id == "project_worlds"]


def bind_builder(text, name, names):
    tree = ast.parse(text)
    (fn,) = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == name]
    if _world_decorators(fn):
        return text
    lines = text.splitlines(keepends=True)
    offset = min([fn.lineno, *(dec.lineno for dec in fn.decorator_list)]) - 1
    lines.insert(offset, _builder_marker(names))
    return "".join(lines)


def original_builder(text, names):
    return text.replace(_builder_marker(names), "", 1)


def _loads_worlds(functions, paths, versions):
    """Check both supported project builders without executing either one."""
    def matches(call, version=None):
        if not call.args or not isinstance(call.args[0], ast.Name) or call.args[0].id != "__file__":
            return False
        if [arg.value if isinstance(arg, ast.Constant) else None for arg in call.args[1:]] != paths:
            return False
        if version is None:
            return not call.keywords
        match call.keywords:
            case [ast.keyword(arg="versions", value=ast.Name(id=name))]:
                return name == version
        return False

    decorators = [d for fn in functions for d in _world_decorators(fn)]
    if len(decorators) == 1 and matches(decorators[0]):
        return True
    match functions:
        case [ast.FunctionDef(body=[*prefix, ast.Return(value=ast.Call() as call)]) as fn]:
            if prefix:
                match prefix:
                    case [ast.If(test=test, body=[ast.Return()], orelse=[])] if not fn.decorator_list:
                        if not _explicit_options(test, fn.args):
                            return False
                    case _:
                        return False
            return isinstance(call.func, ast.Name) and call.func.id == "load_world_project" and matches(call, versions)
    return False


def _explicit_options(test, args):
    """Prove that make_project() skips the optional CLI variant, without running Python."""
    positional = [*args.posonlyargs, *args.args]
    if len(positional) != len(args.defaults):
        return False
    empty = {arg.arg for arg in (args.vararg, args.kwarg) if arg}
    none = {arg.arg for arg, default in zip(positional + args.kwonlyargs, args.defaults + args.kw_defaults)
            if isinstance(default, ast.Constant) and default.value is None}
    conditions = test.values if isinstance(test, ast.BoolOp) and isinstance(test.op, ast.Or) else [test]
    for node in conditions:
        match node:
            case ast.Name(id=name) if name in empty:
                continue
            case ast.Compare(left=ast.Name(id=name), ops=[ast.IsNot()], comparators=[ast.Constant(value=None)]) if name in none:
                continue
            case _:
                return False
    return True


def draft_inputs(snapshot):
    def get(name):
        item = snapshot.get_item(name)
        return item.to_dict() if item is not None else None
    return get


def model_rows(entity, get, *, partial=False):
    rows = entity["data"].get("model_bindings", [])
    if partial:
        # A draft keeps unfinished links even when the model cannot be loaded yet.
        names = dict.fromkeys(row.get("input_ref") for row in rows)
        return {name: item for name in names if name and (item := get(name)) is not None}
    names = dict.fromkeys(row["input_ref"] for row in rows)
    return {name: get(name) for name in names}


def project_inputs(bindings, worlds, get):
    """Include the processing selected by each world without adding a program argument."""
    names = dict.fromkeys(name for alias, name in bindings.items() if alias not in worlds)
    for alias in worlds:
        if ref := get(bindings[alias])["data"].get("workflow_ref"):
            names[ref] = None
    return {name: item for name in names if (item := get(name)) is not None}


def bind_additional(files, worlds, other, rendered=None):
    """Write each new world input once. Keep unchanged inputs from the project."""
    for index, stem in enumerate(sorted(worlds.values())):
        path = stem + "_inputs.json"
        inputs = rendered[stem]["physical_inputs"] if rendered and stem in rendered else json.loads(files[path])
        if index == 0 and other:
            inputs["project_inputs"] = other
        else:
            inputs.pop("project_inputs", None)
        files[path] = json.dumps(inputs, ensure_ascii=False, indent=2) + "\n"


def world_inputs(files, stem, additional):
    inputs = json.loads(files[stem + "_inputs.json"])
    shared = inputs.get("project_inputs", {})
    if not isinstance(shared, dict) or additional.keys() & shared.keys():
        raise ValueError("Invalid or duplicate project input")
    additional.update(shared)
    return inputs


def attach(source, get, occupied=(), *, prepared=()):
    """Expand a legacy program at its accepted revision, without executing its builder."""
    if source.get("format_id") != "aps-project-source-2.0" or source["manifest"].get("physical_worlds"):
        return source
    # A personal generator already supplies the editable physics. Wrapping its
    # builder would change the pinned program and override the generated inputs.
    inputs = source["manifest"]["sections"]["program"]["inputs"]
    if any("prepared" in row and source["bindings"][alias] in prepared for alias, row in inputs.items()):
        return source
    desc = deepcopy(source["manifest"])
    files = dict(source["files"])
    if not _add_worlds(desc, files, source["bindings"], cache(get), occupied):
        return source
    path, name = symbol(desc["sections"]["project"]["symbol"])
    files[path] = bind_builder(files[path], name, desc["physical_worlds"].values())
    return {**source, **finish(desc, files).document()}


def _add_worlds(desc, files, bindings, get, occupied=(), *, partial=False, input_files=None):
    if desc.get("physical_worlds"):
        return True
    if get is None or "project" not in desc["sections"]:
        return False
    worlds, rendered = {}, {}
    for alias, name in bindings.items():
        entity = get(name)
        if not entity or entity.get("format_id") != "experiment-system-1.0":
            continue
        stem = "world" if alias == "world" else alias + "_world"
        while any(
            stem + suffix in files or stem + suffix in occupied for suffix in (".py", "_inputs.json")
        ):
            stem += "_world"
        worlds[alias] = stem
        models = model_rows(entity, get, partial=partial)
        selected = selected_files(entity, models, input_files)
        rendered[stem] = render_world(
            entity, models, explicit_models=True, input_file=stem + "_inputs.json", partial=partial, input_files=selected
        )
        files[stem + ".py"] = rendered[stem]["source_text"]
    if worlds:
        desc["physical_worlds"] = worlds
        bind_additional(files, worlds, project_inputs(bindings, worlds, get), rendered)
    return bool(worlds)


def _copy_name(name, project, pending):
    target = name + "_copy"
    index = 2
    while target in pending or project.get_item(target) is not None:
        target = f"{name}_copy_{index}"
        index += 1
    return target


def updates(parsed, project):
    """Read declared physical edits, allocate immutable names, and rebind the program once."""
    if not parsed.manifest.get("physical_worlds"):
        return parsed, {}
    entities, bindings, files = {}, dict(parsed.bindings), dict(parsed.files)
    desc = deepcopy(parsed.manifest)
    role = desc["sections"]["project"]
    path, builder = symbol(role["symbol"])
    worlds = desc["physical_worlds"]
    functions = [fn for fn in ast.parse(files[path]).body if isinstance(fn, ast.FunctionDef) and fn.name == builder]
    if not _loads_worlds(functions, _world_paths(worlds.values()), role.get("versions")):
        raise PlannerError("WORLD_SOURCE_INVALID", "Подключите объявленные файлы мира к функции проекта")
    additional = {}

    @cache
    def get(name):
        item = project.get_item(name)
        if item is None:
            raise PlannerError(
                "SOURCE_BINDINGS_INVALID", "В проекте отсутствует физический вход", object_name=name
            )
        return item.to_dict()

    for alias, stem in worlds.items():
        current = get(parsed.bindings[alias])
        models = model_rows(current, get)
        path, datafile = stem + ".py", stem + "_inputs.json"
        try:
            physical = world_inputs(files, stem, additional)
            result = read_world_source(files[path], current, models, physical_inputs=physical, templates=files)
            changed, world = result["models"], result["world"]
            if not changed and world == current:
                continue
            renamed = {}
            for origin, model in changed.items():
                previous = project.get_item(origin)
                if previous is not None and previous.to_dict()==model:
                    continue
                target = _copy_name(origin, project, entities) if previous is not None or origin in entities else origin
                model["name"] = target
                entities[target] = model
                renamed[origin] = target
            rename_references(world["data"], renamed)
            authored = world["name"]
            target = authored
            if target in entities or project.get_item(target) is not None:
                target = _copy_name(target, project, entities)
            world["name"] = target
            entities[target] = world
            bindings[alias] = target
            files[path] = rename_inputs(files[path], authored, target, renamed)
            physical["world_name"] = target
            if "model_headers" in physical:
                physical["model_headers"] = {renamed.get(n, n): header for n, header in physical["model_headers"].items()}
            files[datafile] = json.dumps(physical, ensure_ascii=False, indent=2) + "\n"
            desc["sections"]["program"]["inputs"][alias].pop("prepared", None)
        except WORLD_INPUT_ERRORS as error:
            raise PlannerError(
                "WORLD_SOURCE_INVALID", "Проверьте декларации мира, модели и цели в файле " + path
            ) from error
    expected = project_inputs(parsed.bindings, worlds, get)
    # Older projects saved only direct arguments. Restore omissions from the pinned revision.
    if additional != expected and additional != {k: v for k, v in expected.items() if k in parsed.bindings.values()}:
        raise PlannerError(
            "SOURCE_BINDINGS_MISMATCH", "Сверьте входные данные и обработку с сохранённым проектом"
        )
    if not entities and additional == expected:
        return parsed, {}
    selected = project_inputs(bindings, worlds, lambda name: entities[name] if name in entities else get(name))
    if selected != additional:
        bind_additional(files, worlds, selected)
    bind_inputs(parsed, bindings, desc, files)
    return finish(desc, files), entities


def _selected_files(text):
    if not isinstance(text, str) or 'input_file' not in text:
        return set()
    try:
        tree = ast.parse(text)
    except (SyntaxError, TypeError, RecursionError):
        return set()
    return {node.args[0].value for node in ast.walk(tree)
            if isinstance(node, ast.Call) and ast.unparse(node.func) == 'world.input_file'
            and len(node.args) == 1 and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str)}


def update_file_choices(sidecars, choices, *, remaining=None):
    """Keep the registered file names available in Git alongside the chosen scientific inputs."""
    from aps_app.workspaces.source.git import MAX_FILE

    choices = dict(choices)
    changes = {}
    for path, (text, source) in sidecars.items():
        try:
            inputs = json.loads(text)
        except (ValueError, TypeError):
            continue  # Keep a private unfinished edit until validation.
        if not isinstance(inputs, dict):
            continue
        selected = _selected_files(source)
        if 'input_files' not in inputs and not selected:
            continue
        original = inputs.get('input_files', {})
        if not isinstance(original, dict):
            continue
        pinned = dict(original)
        for name in selected:
            if name not in pinned and choices.get(name) is not None:
                pinned[name] = choices[name]
        # A published world keeps its choice when someone uploads a namesake.
        available = {name: ref for name, ref in choices.items() if name not in pinned and ref not in pinned.values()}
        previous = inputs.get('registered_files', {})
        if pinned == original and available == previous:
            continue
        inputs['input_files'] = pinned
        inputs['registered_files'] = available
        encoded = json.dumps(inputs, ensure_ascii=False, indent=2) + '\n'
        size = len(text.encode())
        limit = MAX_FILE if remaining is None else min(MAX_FILE, size + remaining)
        if len(encoded.encode()) > limit:
            # The full project catalogue remains available on the server for the next named selection.
            if pinned == original and not previous:
                continue
            inputs.pop('registered_files')
            encoded = json.dumps(inputs, ensure_ascii=False, indent=2) + '\n'
        changes[path] = encoded
        if remaining is not None:
            remaining -= len(encoded.encode()) - size
    return changes


def fork_file_choices(source, available):
    """Keep automatically listed files in a copy only when that revision transfers their bytes."""
    worlds = source.get('manifest', {}).get('physical_worlds', {})
    changed = {}
    for stem in worlds.values():
        path = stem + '_inputs.json'
        inputs = json.loads(source['files'][path])
        catalogue = inputs.get('registered_files')
        if 'input_files' not in inputs or not isinstance(catalogue, dict):
            continue
        kept = {name: ref for name, ref in catalogue.items() if isinstance(ref, dict) and ref.get('sha256') in available}
        if kept != catalogue:
            if kept:
                inputs['registered_files'] = kept
            else:
                del inputs['registered_files']
            changed[path] = json.dumps(inputs, ensure_ascii=False, indent=2) + '\n'
    if changed:
        files = {**source['files'], **changed}
        return {**source, **parse(source['manifest'], files).document()}
    return source


def refresh(parsed, before, bindings, get, *, registered_files=None, partial=False):
    """Update changed board inputs in the files covered by ordinary three-way merging."""
    desc, files = deepcopy(parsed.manifest), dict(parsed.files)
    bind_inputs(parsed, bindings, desc, files)
    worlds=desc["physical_worlds"]
    changed={alias for alias in worlds if before[alias]!=bindings[alias]}
    shared=files.get('telescope.py') if changed and 'telescope.py' in desc.get('dependencies',[]) else None
    rendered={}
    for alias in (worlds if shared else changed):
        stem=worlds[alias]
        entity=get(bindings[alias])
        filename = stem + '_inputs.json'
        previous = json.loads(files[filename])
        models=model_rows(entity,get)
        choices = {**selected_files(entity, models, registered_files),
                   **previous.get('registered_files', {}), **previous.get('input_files', {})}
        rendered[stem] = render_world(entity, models, explicit_models=True,
                                       input_file=filename, input_files=choices, partial=partial)
        if previous.get('registered_files'):
            side = rendered[stem]['physical_inputs']
            # Keep independent alternatives separate from files that the model now selects.
            used = _selected_files(rendered[stem]['source_text'])
            side['input_files'] = {name: ref for name, ref in side['input_files'].items()
                                   if name in used or name in previous.get('input_files', {})}
            side['registered_files'] = {name: ref for name, ref in previous['registered_files'].items()
                                        if name not in side['input_files']}
    compact={}
    if shared:
        candidates={stem+'.py':data['source_text'] for stem,data in rendered.items()}
        folded=shared_telescope(candidates,worlds,previous=shared)
        if folded and ast.dump(ast.parse(folded['telescope.py']))==ast.dump(ast.parse(shared)):
            compact=folded
    for alias in changed:
        stem=worlds[alias]
        path = stem + '.py'
        files[path] = refresh_world_source(files[path], compact.get(path, rendered[stem]['source_text']))
    bind_additional(files, worlds, project_inputs(bindings, worlds, get),
                    {worlds[alias]: rendered[worlds[alias]] for alias in changed})
    return finish(desc, files)


def verify_worlds(description, files, bindings, snapshot):
    """The queue consumes the same numerical objects that the executable world modules describe."""
    additional = {}
    worlds = description.get("physical_worlds", {})

    @cache
    def get(name):
        return snapshot.get_item(name).to_dict()

    try:
        for alias, stem in worlds.items():
            current = get(bindings[alias])
            inputs = world_inputs(files, stem, additional)
            metadata = inputs.get("world_metadata")
            if metadata is not None and any(current.get(key)!=value for key,value in metadata.items()):
                raise ValueError("metadata")
            native = model_rows(current, get)
            decoded = read_world_source(files[stem + ".py"], current, native, physical_inputs=inputs, templates=files)
            if decoded["models"]:
                raise PlannerError("SOURCE_PREPARATION_STALE", "Физический файл отличается от модели проекта",
                                   object_name=next(iter(decoded["models"])))
            if decoded["world"] != current:
                raise ValueError("world")
        if additional != project_inputs(bindings, worlds, get):
            raise ValueError("project inputs")
    except PlannerError:
        raise
    except WORLD_INPUT_ERRORS as error:
        raise PlannerError(
            "SOURCE_PREPARATION_STALE",
            "Физический файл отличается от входа программы. Примените изменения к проекту.",
        ) from error


def align_board_models(original, entity, project, read):

    models = edited_models(original, entity, read)
    if not models:
        return entity, {}
    entity = deepcopy(entity)
    copies = {}
    for previous, model in models.items():
        name = _copy_name(previous, project, copies)
        model["name"] = name
        copies[name] = model
    rename_references(entity["data"], {key: model["name"] for key, model in models.items()})
    return entity, copies


def configure_inputs(planner, entities):
    """Use the same public configuration operation and ledger as a board edit."""
    # Idempotent publication records sort object keys. Always install instruments before worlds that use them.
    for entity in sorted(entities.values(), key=lambda item:item.get("format_id")=="experiment-system-1.0"):
        result = planner.configure(
            planner.project, entity=json.loads(json.dumps(entity, allow_nan=False)), raise_on_error=False
        )
        if not result.ok:
            raise PlannerError(
                "WORLD_SOURCE_INVALID",
                "Невозможно принять физическую конфигурацию",
                object_name=entity["name"],
            )


def rename_inputs(source, old_world, new_world, models):
    """Update published object names without reformatting the author's numbers, units or comments."""
    import libcst as cst
    from aps_app.projects.code.managed import patch_literal

    def fields(node):
        if not isinstance(node, cst.Dict):
            return {}
        return {entry.key.evaluated_value: entry.value for entry in node.elements
                if isinstance(entry, cst.DictElement) and isinstance(entry.key, cst.SimpleString)}

    implicit = {}

    class Rename(cst.CSTTransformer):
        def visit_Call(self, node):
            if cst.helpers.get_full_name_for_node(node.func) != 'world.settings':
                return
            for arg in node.args:
                if not arg.keyword or arg.keyword.value != 'joint_science':
                    continue
                joint = fields(arg.value)
                observation = joint.get('observation')
                if not isinstance(observation, cst.SimpleString) or observation.evaluated_value != 'array_visibility':
                    continue
                participants = fields(fields(joint.get('config')).get('participants'))
                for name, spec in participants.items():
                    if (models.get(name, name) != name and isinstance(spec, cst.Dict)
                            and not {'station_id', 'input_ref'}.intersection(fields(spec))):
                        implicit[spec] = models[name]

        def leave_Dict(self, original, changed):
            if original not in implicit:
                return changed
            # Keep the existing units and comments, including ones inside the participant.
            spacing = original.lbrace.whitespace_after
            comma = cst.Comma()
            if isinstance(spacing, cst.ParenthesizedWhitespace):
                comma = cst.Comma(whitespace_after=cst.ParenthesizedWhitespace(last_line=spacing.last_line))
            entry = cst.DictElement(cst.SimpleString("'input_ref'"), cst.SimpleString(repr(implicit[original])), comma=comma)
            return changed.with_changes(elements=[entry, *changed.elements])

        def leave_DictElement(self, original, changed):
            if (isinstance(original.key, cst.SimpleString) and original.key.evaluated_value=="input_ref"
                    and isinstance(original.value,cst.SimpleString) and original.value.evaluated_value in models):
                return changed.with_changes(value=patch_literal(changed.value,models[original.value.evaluated_value]))
            return changed

        def leave_Call(self, original, changed):
            name = cst.helpers.get_full_name_for_node(original.func)
            args = list(changed.args)
            for i, arg in enumerate(args):
                if not isinstance(arg.value, cst.SimpleString):
                    continue
                value = arg.value.evaluated_value
                field = arg.keyword.value if isinstance(arg.keyword, cst.Name) else None
                if name in ("World.draft", "WorldSketch") and i == 0 and field is None and value == old_world:
                    args[i] = arg.with_changes(value=patch_literal(arg.value, new_world))
                elif (name, field) in {
                    ("world.model", "name"),
                    ("world.use", "model_name"),
                    ("world.goal", "model_name"),
                    ("world.goal_series", "model_name"),
                    ("world.observe_goals", "model_name"),
                    ("world.place", "model_name"),
                    ("world.bind", "input_ref"),
                    ("world.component", "input_ref"),
                } and value in models:
                    args[i] = arg.with_changes(value=patch_literal(arg.value, models[value]))
            return changed.with_changes(args=args)

    return cst.parse_module(source).visit(Rename()).code


def author_notes(text, program):
    """Keep the original scientific comments when the packaged builder becomes world.py."""
    from io import StringIO
    from tokenize import COMMENT, generate_tokens
    module = ast.parse(text)
    function = next(fn for fn in module.body if isinstance(fn,ast.FunctionDef) and fn.name==program)
    notes = [part.string for part in generate_tokens(StringIO(text).readline)
             if part.type==COMMENT and not part.string.startswith(('# aps:', '#!'))
             and not function.lineno<=part.start[0]<=function.end_lineno]
    for fn in module.body:
        if isinstance(fn,ast.FunctionDef) and (fn.name.startswith(('make_intent','make_config','build_'))
                                               or fn.name=='observing_program'):
            explanation=ast.get_docstring(fn)
            if explanation:
                notes.extend('# '+line if line else '#' for line in explanation.splitlines())
    title=ast.get_source_segment(text,module.body[0]) if ast.get_docstring(module) else ''
    return title, notes


def board_source(entity, bindings, **options):
    """Keep a literal PipelineDefinition when the board has no linear Python representation."""
    try:
        return board_program(entity, bindings, **options)
    except PlannerError as error:
        if error.code not in {"1287_SOURCE_ORDER_UNSUPPORTED", "1296_SOURCE_REFERENCE_UNSUPPORTED",
                              "1298_SOURCE_ROUNDTRIP", "0947_PROJECT_SOURCE_INVALID"}:
            raise
    return generate(entity)


def board_program(entity, bindings, *, read_input=None, input_files=None, partial=False, occupied=()):
    """Build and check the final program once, with its own physical inputs."""
    inputs = {}
    if read_input is not None:
        read_input = cache(read_input)
        if not partial:
            inputs = {name: read_input(name) for name in bindings.values()}
    desired, desc, body = generate_calculation(entity, bindings)
    # The original input size limit applies before we split worlds into files.
    snapshot = text_file(json.dumps({'type': 'MissionProject', 'name': 'experiment', 'items': inputs},
                                    ensure_ascii=False, allow_nan=False, separators=(',', ':')))
    files = {}
    if _add_worlds(desc, files, bindings, read_input, occupied, partial=partial, input_files=input_files):
        _world_main(desc, files, body, partial=partial)
    else:
        desc["data_files"] = ["physical_inputs.json"]
        files["physical_inputs.json"] = snapshot
        files["main.py"] = "\n".join([
            'from pathlib import Path', 'from planner import MissionPlanner',
            'from planner.client.project_inputs import load_project_inputs',
            '', 'INPUT_VERSIONS = {}', '', 'def make_project():',
            '    return load_project_inputs(Path(__file__).with_name("physical_inputs.json"), INPUT_VERSIONS)',
            '', body, '', 'def main():', '    project = make_project()', '    with MissionPlanner(project) as planner:',
            '        return run_experiment(planner, project)', '', 'if __name__ == "__main__":', '    main()', ''])
    parsed = parse(desc, files)
    if parsed.entity != desired:
        fail('Не удалось воспроизвести операции и порядок графа', '1298_SOURCE_ROUNDTRIP')
    return parsed


def canonical_program(source, get):
    """Preserve ready-to-run folders and expand legacy single-file programs."""
    if source["manifest"].get("physical_worlds"):
        return source
    parsed = parse(source["manifest"], source["files"])
    desc, files = parsed.manifest, dict(parsed.files)
    if not _add_worlds(desc, files, parsed.bindings, cache(get)):
        return parsed.document()
    program = desc["sections"]["program"]
    path, function = symbol(program["symbol"])
    # The program itself, including comments and free analysis inside it, remains verbatim.
    from aps_app.projects.code.population import emit
    body = parsed.modules[path].code_for_node(parsed.function).strip("\n") + emit(parsed.entity)
    desc["sections"] = {k: v for k, v in desc["sections"].items() if k in ("project", "program", "analysis")}
    analysis = desc["sections"].get("analysis")
    if analysis:
        script, name = symbol(analysis["symbol"])
        if script == path:
            script = name + ".py"
            if script in files or script == "telescope.py":
                fail("Выберите отдельное имя для функции анализа")
            files[script] = analysis_script(parsed.modules[path], name)
            analysis["symbol"] = f"{script}:{name}"
    for row in program["inputs"].values():
        row.pop("prepared", None)
    if desc.get("generators"):
        # Managed worlds prepare their actual program inputs. Personal generator contracts stay in legacy workspaces.
        desc.pop("parameters", None)
        for generator in desc["generators"].values():
            generator.update(entrypoint=path, files=[path, *(stem+".py" for stem in desc["physical_worlds"].values())],
                             data_files=[stem+"_inputs.json" for stem in desc["physical_worlds"].values()], parameters=[])
            if analysis:
                generator["files"].append(script)
    _world_main(desc, files, body)
    title, notes = author_notes(parsed.files[path], function)
    if title:
        files[path] = title + "\n\n" + files[path]
    if notes:
        physical = desc["physical_worlds"].get("world", next(iter(desc["physical_worlds"].values()))) + ".py"
        files[physical] = "\n".join(notes) + "\n\n" + files[physical]
    return parse(desc, files).document()


def _world_main(desc, files, body, *, partial=False):
    desc["sections"]["project"].pop("versions", None)
    path, function = symbol(desc["sections"]["program"]["symbol"])
    preparation = bool(desc.get("generators"))
    world_files = ", ".join(map(repr, _world_paths(desc["physical_worlds"].values())))
    launcher = "run_world_program(main, make_project, __file__)" if preparation else "main()"
    imports = "load_world_project, run_world_program" if preparation else "load_world_project"
    files[path] = (
        "from planner import MissionPlanner\n"
        f"from planner.world_source import {imports}\n\n"
        "def make_project():\n"
        f"    return load_world_project(__file__, {world_files})\n\n\n"
        + body
        + "\n\n\n"
        "def main():\n"
        "    project = make_project()\n"
        "    with MissionPlanner(project) as planner:\n"
        f"        return {function}(planner, project)\n\n\n"
        'if __name__ == "__main__":\n'
        f"    {launcher}\n"
    )
    if not partial:
        common = shared_telescope(files,desc.get('physical_worlds',{}))
        if common:
            files.update(common)
            desc.setdefault('dependencies',[]).append('telescope.py')
            for generator in desc.get('generators',{}).values():
                generator['files'].append('telescope.py')
