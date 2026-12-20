"""Static projections between a personal Git tree, graph and physical worlds."""

from difflib import SequenceMatcher

from aps_app.projects.code import managed, project_source
from aps_app.projects.code.embedded import read_manifest
from aps_app.projects.code.preparation import direct_models
from aps_app.workspaces.source.sync import synchronized_changes
from aps_app.projects.code.physical_sources import model_rows, preserve_json_numbers, refresh
from aps_app.workspaces.source.git import MAX_FILES, MAX_TREE, text_file
from planner.errors import PlannerError
from planner.world_source import edited_models, read_world_source


def private_worlds(parsed, snapshot):
    worlds = {}
    def get(name):
        item = snapshot.get_item(name)
        if item is None:
            raise PlannerError('PROJECT_OBJECT_NOT_FOUND', 'Укажите существующий объект проекта')
        return item.to_dict()
    for alias, stem in getattr(parsed, 'manifest', {}).get('physical_worlds', {}).items():
        world = get(parsed.bindings[alias])
        models = model_rows(world, get)
        path = stem + '.py'
        result = read_world_source(parsed.files[path], world, models, partial=True, templates=parsed.files)
        worlds[alias] = {**result, 'models': {**models, **result['models']}, 'path': path}
    return worlds


def editor_files(service, row, edits):
    repo = service.repository(row['project_id'], row['id'])
    head = row['head_commit']
    if not isinstance(edits, dict) or len(edits) > MAX_FILES:
        raise PlannerError('WORKSPACE_FILE_SELECTION', 'Передайте открытые Python-файлы рабочей области')
    files = repo.files(head)
    desc = read_manifest(files, lambda path: repo.content(head, path))
    declared = project_source.declared_paths(desc) if desc else ['workflow.py']
    if any(path not in declared or not path.endswith('.py') for path in edits):
        raise PlannerError('WORKSPACE_FILE_SELECTION', 'Выберите Python-файл, объявленный в этом графе')
    for value in edits.values():
        text_file(value)
    if sum(len(edits[path].encode()) if path in edits else meta['bytes'] for path, meta in files.items()) > MAX_TREE:
        raise PlannerError('WORKSPACE_TREE_LIMIT', 'Комплект файлов слишком велик')
    return synchronized_changes(repo, head, edits)


def editor_projection(service, row, edits, snapshot, bindings):
    parsed = service.projection(row, edits=edits)
    path = getattr(parsed, 'path', 'workflow.py')
    files = getattr(parsed, 'files', {path:parsed.text})
    worlds = private_worlds(parsed, snapshot)
    direct = direct_models.read(parsed.manifest, files, parsed.bindings) if hasattr(parsed, 'manifest') else None
    visible = {path, *edits, *(role['path'] for role in worlds.values())}
    return {'graph':parsed.entity, 'bindings':getattr(parsed, 'bindings', bindings), 'graph_path':path,
            'worlds':worlds, 'files':{name:text for name,text in files.items() if name in visible and name.endswith('.py')},
            **({'inputs': {key: direct[name] for key, name in parsed.bindings.items()}} if direct else {})}



_ABSENT = object()


def merge_fields(base, local, incoming):
    """Retain personal source changes when the board changed a different field."""
    if incoming == base or incoming == local:
        return local
    if local == base:
        return incoming
    if all(isinstance(item, dict) for item in (base, local, incoming)):
        result = {}
        for key in dict.fromkeys((*local, *incoming, *base)):
            value = merge_fields(base.get(key, _ABSENT), local.get(key, _ABSENT), incoming.get(key, _ABSENT))
            if value is not _ABSENT:
                result[key] = value
        return result
    raise PlannerError('WORKSPACE_CONFLICT', 'Поле изменили в обоих окнах. Сравните правки перед принятием.')


def changed_sources(before, after):
    files = {path: text for path, text in after.items() if path.endswith('.py') and text != before.get(path)}
    ranges = {}
    for path, text in files.items():
        original = before.get(path, '').split('\n')
        proposed = text.split('\n')
        ranges[path] = [op[1:] for op in SequenceMatcher(None, original, proposed).get_opcodes() if op[0] != 'equal']
    return {'files': files, 'line_changes': ranges}


def board_projection(service, row, board, snapshot, base_bindings):
    parsed = service.projection(row)
    graph = parsed.entity
    if 'graph' in board:
        accepted = snapshot.get_item(row['graph_name']).to_dict()
        graph = merge_fields(accepted, graph, board['graph'])
    if not hasattr(parsed, 'manifest'):
        if board.get('worlds') or board.get('inputs'):
            raise PlannerError('WORLD_MODULE_SELECTION', 'У этого графа нет объявленного файла мира')
        result = managed.patch(parsed.text, graph)
        return changed_sources({'workflow.py':parsed.text}, {'workflow.py':result.text})
    bindings = parsed.bindings
    if 'bindings' in board:
        bindings = merge_fields(base_bindings, bindings, board['bindings'])
    desired = project_source.patch_parsed(parsed, graph, bindings=bindings)
    overrides = board.get('worlds', {})
    roles = desired.manifest.get('physical_worlds', {})
    if not isinstance(overrides, dict) or set(overrides) - roles.keys():
        raise PlannerError('WORLD_MODULE_SELECTION', 'Выберите мир или эталон из этой программы')
    prior = dict(parsed.bindings)
    entities = {}
    private = private_worlds(parsed, snapshot) if overrides else {}
    for alias, value in overrides.items():
        name = bindings[alias]
        world, models = value['world'], value['models']
        if not isinstance(world, dict) or not isinstance(models, dict):
            raise PlannerError('WORLD_DEFINITION_REQUIRED', 'Заполните описание мира и его моделей')
        if name == parsed.bindings[alias]:
            base = snapshot.get_item(name).to_dict()
            def model(key):
                return snapshot.get_item(key).to_dict()
            initial_models = model_rows(base, model)
            world = preserve_json_numbers(base, world)
            drafts = {**initial_models, **preserve_json_numbers(initial_models, models, physical_models=True)}
            drafts.update(edited_models(base, world, drafts.__getitem__))
            world = merge_fields(base, private[alias]['world'], world)
            models = merge_fields(initial_models, private[alias]['models'], drafts)
        # Two roles may refer to a common model; conflicting edits are incomplete.
        for key, entity in [(name, world), *models.items()]:
            if key in entities and entities[key] != entity:
                raise PlannerError('WORLD_SHARED_MODEL_CONFLICT', 'У одной общей модели разные значения')
            entities[key] = entity
        prior[alias] = None  # The object changed in the form before an immutable name exists.
    def get(name):
        if name in entities:
            return entities[name]
        obj = snapshot.get_item(name)
        if obj is None:
            raise PlannerError('PROJECT_OBJECT_NOT_FOUND', 'Укажите существующий объект модели')
        return obj.to_dict()
    if any(prior.get(alias) != bindings.get(alias) for alias in roles):
        desired = refresh(desired, prior, bindings, get, partial=True)
    if board.get('inputs') or (not roles and bindings != parsed.bindings):
        direct = direct_models.read(parsed.manifest, parsed.files, parsed.bindings)
        overrides = board.get('inputs', {})
        if not isinstance(overrides, dict) or set(overrides) - bindings.keys() or (overrides and not direct):
            raise PlannerError('SOURCE_BINDINGS_INVALID', 'Выберите модель этой программы')
        if direct:
            inputs = {}
            for alias, name in bindings.items():
                base = get(name)
                value = direct.get(name, base)
                if alias in overrides:
                    value = merge_fields(base, value, preserve_json_numbers(base, overrides[alias]))
                if not isinstance(value, dict) or value.get('name') != name or value.get('type') != 'ExperimentIntent':
                    raise PlannerError('SOURCE_INPUT_INVALID', 'Измените параметры выбранной модели')
                if name in inputs and inputs[name] != value:
                    raise PlannerError('WORKSPACE_CONFLICT', 'Проверьте изменения общей модели')
                inputs[name] = value
            files = direct_models.write(desired.manifest, desired.files, inputs)
            return changed_sources(parsed.files, files)
    return changed_sources(parsed.files, desired.files)
