"""Publish editable, executable worlds alongside the MissionPlanner program."""

import ast
from copy import deepcopy
from functools import cache
import json

from aps_app.projects.code.managed import generate
from aps_app.projects.code.preparation import direct_models
from aps_app.projects.code.project_source import bind_inputs, fail, finish, generate_calculation, parse
from aps_app.workspaces.source.git import text_file
from planner.errors import PlannerError
from planner.world_source import (edited_models, read_world_source, refresh_world_source, render_world,
                                  rename_references, selected_files, shared_telescope)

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


def draft_inputs(snapshot):
    def get(name):
        item = snapshot.get_item(name)
        return item.to_dict() if item is not None else None
    return get


def snapshot_inputs(snapshot, *, prepared=False):
    """Reuse the accepted inputs of one immutable revision during a single operation."""
    @cache
    def get(name):
        item = snapshot.get_item(name)
        if item is None:
            if prepared:
                raise PlannerError("SOURCE_PREPARATION_STALE", "Примените изменения входов к проекту")
            raise PlannerError("PROJECT_OBJECT_NOT_FOUND", "Укажите существующий объект проекта")
        return item.to_dict()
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


def _read_inputs(files, stem):
    from planner.world_source import world_inputs_from_source
    return world_inputs_from_source(files[stem + ".py"])


def _write_inputs(files, stem, inputs):
    from planner.world_source import with_world_inputs
    path = stem + ".py"
    files[path] = with_world_inputs(files[path], inputs)


def bind_additional(files, worlds, other, rendered=None):
    """Keep auxiliary objects in exactly one world."""
    for index, stem in enumerate(sorted(worlds.values())):
        refreshed = rendered and stem in rendered
        inputs = rendered[stem]["physical_inputs"] if refreshed else _read_inputs(files, stem)
        expected = other if index == 0 else {}
        if not refreshed and inputs.get("project_inputs", {}) == expected:
            continue
        if expected:
            inputs["project_inputs"] = expected
        else:
            inputs.pop("project_inputs", None)
        _write_inputs(files, stem, inputs)


def _decode_world(files, stem, current, models, additional):
    """Reuse the draft and auxiliary data decoded along with the physical models."""
    result = read_world_source(files[stem + '.py'], current, models, templates=files, include_inputs=True)
    inputs = result['physical_inputs']
    shared = inputs.get("project_inputs", {})
    if (not isinstance(shared, dict) or additional.keys() & shared.keys()
            or any(result["world"].get(key) != value for key, value in inputs.get("world_metadata", {}).items())):
        raise PlannerError("SOURCE_BINDINGS_MISMATCH", "Сверьте дополнительные входы и метаданные мира")
    additional.update(shared)
    return result, inputs


def _add_worlds(desc, files, bindings, get, occupied=(), *, partial=False, input_files=None):
    if get is None:
        return False
    worlds, rendered = {}, {}
    for alias, name in bindings.items():
        entity = get(name)
        if not entity or entity.get("format_id") != "experiment-system-1.0":
            continue
        stem = "world" if alias == "world" or len(bindings) == 1 else alias + "_world"
        while stem + ".py" in files or stem + ".py" in occupied:
            stem += "_world"
        worlds[alias] = stem
        models = model_rows(entity, get, partial=partial)
        selected = selected_files(entity, models, input_files)
        rendered[stem] = render_world(
            entity, models, explicit_models=True, partial=partial, input_files=selected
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


def source_inputs(parsed):
    """Build the same objects as load_world_project without executing workspace Python."""
    from planner.domain import MissionProject
    from planner.domain.jobs import artifact_references

    files, worlds = parsed.files, parsed.manifest["physical_worlds"]
    entities, extra, choices = {}, {}, {}
    try:
        for alias, stem in worlds.items():
            name = parsed.bindings[alias]
            result, physical = _decode_world(files, stem, {"name": name}, {}, extra)
            choices.update(physical.get("input_files", {}))
            world = result["world"]
            if world["name"] != name or name in entities or name in result["models"]:
                raise PlannerError("SOURCE_BINDINGS_MISMATCH", "Сверьте имена миров и вызовы project.get_item")
            for key, model in result["models"].items():
                if key in entities and entities[key] != model:
                    raise PlannerError("WORLD_SHARED_MODEL_CONFLICT", "Два мира определяют разные модели с одним именем")
                entities[key] = model
            entities[name] = world
        if extra.keys() & entities.keys() or "metadata" in (entities.keys() | extra.keys()):
            raise PlannerError("WORLD_OBJECT_DUPLICATE", "Имена входов заняты объектами проекта")
        entities.update(extra)
        if (any(value["name"] != key for key, value in entities.items())
                or project_inputs(parsed.bindings, worlds, entities.get) != extra):
            raise PlannerError("SOURCE_BINDINGS_MISMATCH", "Проверьте имена и привязки входов проекта")
        # These worlds were built above. Compare MSB's native reconstruction directly.
        for alias in worlds:
            model_rows(entities[parsed.bindings[alias]], entities.__getitem__)
        project = MissionProject.from_dict({"type": "MissionProject", "name": "experiment", "items": entities})
        if project.to_dict()["items"] != entities:
            raise PlannerError("SOURCE_BINDINGS_MISMATCH", "Проверьте состав входных объектов MSB")
        required = {ref.sha256 for ref in artifact_references(entities)}
        selected = {name: ref for name, ref in choices.items() if ref["sha256"] in required}
        return entities, selected
    except PlannerError:
        raise
    except WORLD_INPUT_ERRORS as error:
        raise PlannerError("SOURCE_BINDINGS_MISMATCH", "Проверьте входные объекты и привязки мира") from error


def updates(parsed, project):
    """Read declared physical edits, allocate immutable names, and rebind the program once."""
    if not parsed.manifest.get("physical_worlds"):
        models = direct_models.read(parsed.manifest, parsed.files, parsed.bindings)
        if not models:
            return parsed, {}
        changes, targets = {}, {}
        for name, model in models.items():
            previous = project.get_item(name)
            if previous is not None and previous.to_dict() == model:
                continue
            target = name if previous is None else _copy_name(name, project, models.keys() | changes.keys())
            changes[target] = {**model, 'name': target}
            targets[name] = target
        if not changes:
            return parsed, {}
        bindings = {key: targets.get(name, name) for key, name in parsed.bindings.items()}
        desired = {name: changes.get(name) or models[name] for name in bindings.values()}
        files = direct_models.write(parsed.manifest, parsed.files, desired)
        updated = parse(parsed.manifest, files)
        desc = deepcopy(parsed.manifest)
        bind_inputs(updated, bindings, desc, files)
        return finish(desc, files), changes
    entities, bindings, files = {}, dict(parsed.bindings), dict(parsed.files)
    desc = deepcopy(parsed.manifest)
    worlds = desc["physical_worlds"]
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
        path = stem + ".py"
        try:
            result, physical = _decode_world(files, stem, current, models, additional)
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
            _write_inputs(files, stem, physical)
            desc["sections"]["program"]["inputs"][alias].pop("prepared", None)
        except WORLD_INPUT_ERRORS as error:
            raise PlannerError(
                "WORLD_SOURCE_INVALID", "Проверьте декларации мира, модели и цели в файле " + path
            ) from error
    expected = project_inputs(parsed.bindings, worlds, get)
    if additional != expected:
        raise PlannerError(
            "SOURCE_BINDINGS_MISMATCH", "Сверьте входные данные и обработку с сохранённым проектом"
        )
    if not entities:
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


def update_file_choices(sources, choices, *, remaining=None):
    """Keep the registered file names available in Git alongside the chosen scientific inputs."""
    from aps_app.workspaces.source.git import MAX_FILE
    from planner.world_source import world_inputs_from_source, with_world_inputs

    choices = dict(choices)
    changes = {}
    for path, source in sources.items():
        try:
            inputs = world_inputs_from_source(source)
        except (ValueError, TypeError, SyntaxError, PlannerError, RecursionError):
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
        encoded = with_world_inputs(source, inputs)
        size = len(source.encode())
        limit = MAX_FILE if remaining is None else min(MAX_FILE, size + remaining)
        if len(encoded.encode()) > limit:
            # The full project catalogue remains available on the server for the next named selection.
            if pinned == original and not previous:
                continue
            inputs.pop('registered_files')
            encoded = with_world_inputs(source, inputs)
        changes[path] = encoded
        if remaining is not None:
            remaining -= len(encoded.encode()) - size
    return changes


def fork_file_choices(source, available):
    """Keep automatically listed files in a copy only when that revision transfers their bytes."""
    worlds = source.get('manifest', {}).get('physical_worlds', {})
    if not worlds:
        return source
    files = dict(source['files'])
    for stem in worlds.values():
        inputs = _read_inputs(files, stem)
        catalogue = inputs.get('registered_files')
        if 'input_files' not in inputs or not isinstance(catalogue, dict):
            continue
        kept = {name: ref for name, ref in catalogue.items() if isinstance(ref, dict) and ref.get('sha256') in available}
        if kept != catalogue:
            if kept:
                inputs['registered_files'] = kept
            else:
                del inputs['registered_files']
            _write_inputs(files, stem, inputs)
    if files != source['files']:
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
        previous = _read_inputs(files, stem)
        models=model_rows(entity,get)
        choices = {**selected_files(entity, models, registered_files),
                   **previous.get('registered_files', {}), **previous.get('input_files', {})}
        rendered[stem] = render_world(entity, models, explicit_models=True,
                                       input_files=choices, partial=partial)
        side = rendered[stem]['physical_inputs']
        if partial:
            # Preview edits do not replace the header of the saved world.
            side['world_metadata'] = previous.get('world_metadata', {})
        if previous.get('registered_files'):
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
    # Give the writer all inputs at once. Dropping project_inputs between
    # updates would expand shared Python literals in the training examples.
    originals = files.copy()
    for alias in changed:
        stem = worlds[alias]
        path = stem + '.py'
        files[path] = compact.get(path, rendered[stem]['source_text'])
    bind_additional(files, worlds, project_inputs(bindings, worlds, get),
                    {worlds[alias]: rendered[worlds[alias]] for alias in changed})
    for alias in changed:
        path = worlds[alias] + '.py'
        files[path] = refresh_world_source(originals[path], files[path])
    return finish(desc, files)


def verify_worlds(description, files, bindings, snapshot):
    """The queue consumes the same numerical objects that the executable world modules describe."""
    additional = {}
    worlds = description.get("physical_worlds", {})

    get = snapshot_inputs(snapshot, prepared=True)
    try:
        for alias, stem in worlds.items():
            current = get(bindings[alias])
            decoded, _ = _decode_world(files, stem, current, model_rows(current, get), additional)
            if decoded["models"]:
                raise PlannerError("SOURCE_PREPARATION_STALE", "Физический файл отличается от модели проекта",
                                   object_name=next(iter(decoded["models"])))
            if decoded["world"] != current:
                raise PlannerError("SOURCE_PREPARATION_STALE", "Примените изменения мира к проекту")
        if additional != project_inputs(bindings, worlds, get):
            raise PlannerError("SOURCE_PREPARATION_STALE", "Примените изменения входов к проекту")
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
                elif name == "world.project.get_item" and i == 0 and value in models:
                    args[i] = arg.with_changes(value=patch_literal(arg.value, models[value]))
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


def board_source(entity, bindings, **options):
    """Keep a literal PipelineDefinition when the board has no linear Python representation."""
    try:
        return board_program(entity, bindings, **options)
    except PlannerError as error:
        if error.code not in {"1287_SOURCE_ORDER_UNSUPPORTED", "1296_SOURCE_REFERENCE_UNSUPPORTED",
                              "1298_SOURCE_ROUNDTRIP", "0947_PROJECT_SOURCE_INVALID"}:
            raise
    return generate(entity)


def _name_experiment(desc, files):
    """Emit the same callable that will run in an independent Python process."""
    program = desc['sections']['program']
    options = [repr(program['graph_name'])]
    if 'graph_metadata' in program:
        options.append(f"graph_metadata={program['graph_metadata']!r}")
    if desc.get('dependencies'):
        options.append(f"dependencies={desc['dependencies']!r}")
    worlds = desc.get('physical_worlds', {})
    if worlds != {'world': 'world'}:
        options.append(f'worlds={worlds!r}')
    decorator = "@experiment(" + ", ".join(options) + ")\n"
    files['main.py'] = ("from planner import experiment\n\n\n"
                        + files['main.py'].replace("def run_experiment(", decorator + "def run_experiment(", 1))


def board_program(entity, bindings, *, read_input=None, input_files=None, partial=False, occupied=()):
    """Build and check the final program once, with its own physical inputs."""
    from aps_app.projects.code.embedded import snapshot_builder
    if read_input is not None:
        read_input = cache(read_input)
    desired, desc, body = generate_calculation(entity, bindings)
    files = {}
    if _add_worlds(desc, files, bindings, read_input, occupied, partial=partial, input_files=input_files):
        files['main.py'] = body + '\n'
        if not partial and (common := shared_telescope(files, desc['physical_worlds'])):
            files.update(common)
            desc.setdefault('dependencies', []).append('telescope.py')
    else:
        from pprint import pformat
        inputs = {name: read_input(name) for name in bindings.values()} if read_input and not partial else {}
        snapshot = {'type': 'MissionProject', 'name': 'experiment', 'items': inputs}
        text_file(json.dumps(snapshot, ensure_ascii=False, allow_nan=False, separators=(',', ':')))
        direct = inputs and all(item and item.get('type') == 'ExperimentIntent' for item in inputs.values())
        snapshot_builder(desc, not direct)
        if direct:
            files['main.py'] = '\n'.join([
                'from planner.domain import MissionProject',
                'from planner.client.project_inputs import run_local_experiment',
                '', 'def make_project():',
                '    return MissionProject.from_dict(' + pformat(snapshot, sort_dicts=False, width=110) + ')',
                '', body, '', 'def main():', '    return run_local_experiment(make_project(), run_experiment)',
                '', 'if __name__ == "__main__":', '    main()', ''])
        else:
            files["main.py"] = "\n".join([
                'from planner import MissionPlanner',
                'from planner.domain import MissionProject',
                'from planner.client.project_inputs import apply_input_versions',
                '', 'INPUT_VERSIONS = {}', '', 'def make_project():',
                '    project = MissionProject.from_dict(' + pformat(snapshot, sort_dicts=False, width=110) + ')',
                '    return apply_input_versions(project, INPUT_VERSIONS)',
                '', body, '', 'def main():', '    project = make_project()', '    with MissionPlanner(project) as planner:',
                '        return run_experiment(planner, project)', '', 'if __name__ == "__main__":', '    main()', ''])
    _name_experiment(desc, files)
    from aps_app.projects.code.population import emit
    if search := emit(desired):
        if desc.get('physical_worlds'):
            desc.setdefault('dependencies', []).append('variants.py')
            files['variants.py'] = search.strip() + '\n'
        else:
            files['main.py'] += search
    parsed = parse(desc, files)
    if parsed.entity != desired:
        fail('Не удалось воспроизвести операции и порядок графа', '1298_SOURCE_ROUNDTRIP')
    return parsed
