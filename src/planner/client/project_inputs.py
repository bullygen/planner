"""Portable, named versions of authored inputs shared by a Python project and the board."""
import json
import os
import sys
from copy import deepcopy
from pathlib import Path

from planner.domain import DataProduct, ExperimentIntent
from planner.errors import PlannerError


def version_changes(before, after, path=()):
    """Compare native serialized configuration. Rows are addressed within one immutable base."""
    if type(before) is type(after):
        if isinstance(before, dict) and before.keys() == after.keys():
            return [change for key in before for change in version_changes(before[key], after[key], (*path, key))]
        if isinstance(before, list) and len(before) == len(after):
            return [change for i, (old, new) in enumerate(zip(before, after))
                    for change in version_changes(old, new, (*path, i))]
        if before == after:
            return []
    return [[list(path), deepcopy(after)]]


def version_data(spec, get):
    if 'snapshot' in spec:
        return spec['snapshot']
    item = get(spec['base'])
    if item is None:
        raise PlannerError('SOURCE_INPUT_MISSING', 'Отсутствует базовая версия физического входа', object_name=spec['base'])
    data = item.to_dict()
    try:
        for path, value in spec['changes']:
            owner = data
            for part in path[:-1]:
                owner = owner[part]
            owner[path[-1]] = deepcopy(value)
    except (ValueError, KeyError, IndexError, TypeError) as error:
        raise PlannerError('SOURCE_INPUT_INVALID', 'Путь изменения отсутствует в исходной конфигурации') from error
    return data


def apply_input_versions(project, versions):
    """Restore explicit input snapshots into a freshly built MissionProject."""
    types = {cls.__name__: cls for cls in (ExperimentIntent, DataProduct)}
    for name, spec in versions.items():
        data = version_data(spec, project.get_item)
        if data.get('type') not in types or name != data.get('name'):
            raise PlannerError('SOURCE_INPUT_INVALID', 'Нужна именованная конфигурация мира или модели')
        item = types[data['type']].from_dict(data)
        previous = project.get_item(name)
        if previous is None:
            project.add_item(item)
        elif previous.to_dict() != item.to_dict():
            raise PlannerError('SOURCE_INPUT_CONFLICT', 'Версия с этим именем имеет другое содержание', object_name=name)
    return project


def load_project_inputs(path, versions=None):
    """Open the physical inputs saved with a Python program from the board."""
    from planner.domain import MissionProject
    project = MissionProject.from_dict(json.loads(Path(path).read_text(encoding='utf-8')))
    return apply_input_versions(project, versions or {})


def preparation_context():
    """Opt in to input preparation; ordinary program arguments also work inside a RunScript."""
    if sys.argv[1:2] != ['--prepare-inputs']:
        return None
    path = os.environ.get('APS_SCRIPT_CONTEXT')
    if not path:
        raise PlannerError('SOURCE_INPUT_CONTEXT', 'Подготовка требует контекста задания и объявленного JSON-выхода project')
    context = json.loads(Path(path).read_text(encoding='utf-8'))
    if 'project' not in context['outputs'] or len(context['argv']) > 2:
        raise PlannerError('SOURCE_INPUT_CONTEXT', 'Укажите выход project и не более одного JSON-словаря параметров')
    return context


def collection_slot(document, target):
    """Resolve one explicitly pageable row list in a prepared snapshot."""
    if isinstance(target, (list, tuple)) and all(isinstance(key, str) and key for key in target):
        if len(target) == 3 and target[0] == 'entities' and target[2] in ('observations', 'transfers'):
            entity = next((row for row in document['entities'] if row.get('name') == target[1]), {})
            if entity.get('type') == 'DataProduct' and entity.get('format_id') == 'experiment-system-1.0':
                data = entity.get('data')
                if isinstance(data, dict) and isinstance(data.get(target[2]), list):
                    return data, target[2]
        if len(target) == 2 and target[0] == 'collections':
            bases = document.get('collections', {})
            if isinstance(bases.get(target[1]), list):
                return bases, target[1]
    raise PlannerError('PREPARATION_COLLECTION_INVALID', 'Укажите список наблюдений, передач или исходных строк генератора')


def write_prepared_inputs(project, context, bindings, *, collections=None, page_outputs=None):
    """Write configurations and optional row lists into the declared RunScript outputs.

    page_outputs maps a target tuple to ordered output names. Each named JSON
    page is a separate, bounded script artifact. The main output retains its
    ordinary shape for callers without pages.
    """
    items = [item.to_dict() for item in project.get_items() if item.name != 'metadata']
    output = {'format_id': 'aps-prepared-configurations-1.0', 'entities': items, 'bindings': bindings}
    if collections is not None:
        output['collections'] = dict(collections)
    if page_outputs:
        output['format_id'] = 'aps-prepared-configurations-1.1'
    used = {'project'}
    for target, names in (page_outputs or {}).items():
        owner, key = collection_slot(output, target)
        rows = owner[key]
        if (not isinstance(names, (list, tuple)) or not names or any(
                not isinstance(name, str) or name not in context['outputs'] for name in names)
                or len(set(names)) != len(names) or used.intersection(names)):
            raise PlannerError('PREPARATION_COLLECTION_INVALID', 'Каждой странице нужен отдельный объявленный выход')
        used.update(names)
        size = (len(rows) + len(names) - 1) // len(names)
        for index, name in enumerate(names):
            page = rows[index*size:(index+1)*size]
            Path(context['outputs'][name]).write_text(json.dumps(page, ensure_ascii=False, allow_nan=False), encoding='utf-8')
        owner[key] = []
        output.setdefault('collection_pages', []).append({'target':list(target), 'outputs':list(names)})
    Path(context['outputs']['project']).write_text(json.dumps(output, ensure_ascii=False, allow_nan=False), encoding='utf-8')


def add_project_inputs(project, inputs):
    """Add missing objects or check that existing inputs have the same content."""
    pending = []
    for item in inputs.get_items():
        if item.name == 'metadata':
            continue
        existing = project.get_item(item.name)
        if existing is None:
            pending.append(item)
        elif existing.fingerprint() != item.fingerprint():
            raise PlannerError('SOURCE_INPUT_CONFLICT',
                               f'В проекте уже есть другая постановка «{item.name}». Выберите новое имя проекта.',
                               object_name=item.name)
    for item in pending:
        project.add_item(item)


def program_inputs(project, manifest, *, name):
    """Copy the program's input objects and the physical models bound to its world."""
    from planner.domain import MissionProject
    from planner.program_source import program_bindings
    bindings = program_bindings(manifest)
    names = set(bindings.values())
    world = project.get_item(bindings['world'])
    if world is None:
        raise PlannerError('SOURCE_INPUT_MISSING', 'В проекте отсутствует мир этой программы')
    names.update(row['input_ref'] for row in world.data['model_bindings'])
    inputs = MissionProject(name=name)
    for key in sorted(names):
        item = project.get_item(key)
        if item is None:
            raise PlannerError('SOURCE_INPUT_MISSING', f'В проекте отсутствует вход «{key}»')
        inputs.add_item(item.clone())
    return inputs


def generator_origin(generator, *, base=None):
    """Record the exact functions used to build a scientific input for replay."""
    import hashlib
    import inspect

    def identity(function):
        return hashlib.sha256(inspect.getsource(function).encode()).hexdigest()

    origin = {'generator': generator.__name__, 'source_sha256': identity(generator)}
    if base is not None and generator is not base:
        origin['base_source_sha256'] = identity(base)
    return origin


def load_experiment(entry):
    """Import the trusted main.py next to a study without executing the experiment."""
    from runpy import run_path
    return run_path(str(Path(entry).resolve().with_name('main.py')))['run_experiment']


def create_project(calculate):
    """Build fresh MSB inputs from the world next to the program."""
    from planner.world_source import load_world_project
    modules = getattr(calculate, '__experiment__', {}).get('worlds') or {'world': 'world'}
    return load_world_project(calculate.__code__.co_filename, *(stem + '.py' for stem in modules.values()))


def run_local_experiment(project, calculate, *, data_root=None, project_id=None,
                         ephemeris=None, eop=None, soap_files=None, inputs=()):
    """Run on this project's own objects and keep the outputs available for inspection."""
    from uuid import uuid4

    from planner import MissionPlanner
    from planner.domain.jobs import artifact_references
    from planner.storage.local_project_store import ProjectStore, file_digest
    from planner.plugins.twin.spacecraft.soap_storage import catalogue_root, pin_inputs, requires_soap

    root = data_root or os.getenv('PLANNER_DATA_ROOT') or 'results'
    ephemeris = ephemeris or os.getenv('PLANNER_EPHEMERIS')
    eop = eop or os.getenv('PLANNER_EOP')
    tables = soap_files or os.getenv('PLANNER_SOAP_FILES')
    snapshot = project.to_dict()
    required = {ref.sha256: ref for ref in artifact_references(snapshot)}
    sources = [Path(path) for path in inputs]
    if required and (ephemeris or eop):
        from planner.plugins.science.astrometry.ariadna_inputs import CATALOGUES
        if not eop:
            import ariadna_data
            eop = ariadna_data.catalogue_directory() / 'EOPC04_14_IAU2000_62-now.cat'
        sources.extend([Path(eop), *(Path(eop).parent / name for name in CATALOGUES)])
        if ephemeris:
            sources.append(Path(ephemeris))
    supplied = {file_digest(path): path for path in sources}
    if missing := required.keys() - supplied.keys():
        raise PlannerError('SOURCE_INPUT_MISSING', 'Проверьте PLANNER_EPHEMERIS, PLANNER_EOP и входные файлы: ' +
                           ', '.join(required[key].name for key in sorted(missing)))
    if requires_soap(snapshot):
        if not tables:
            local = catalogue_root(root) / 'Files'
            tables = local if local.is_dir() else catalogue_root() / 'Files'
        if not Path(tables).is_dir():
            raise PlannerError('SOURCE_INPUT_MISSING', 'Задайте PLANNER_SOAP_FILES с каталогом Files модели SOAP')
    else:
        tables = None
    store = ProjectStore(root)
    if project_id and store.project_path(project_id).exists():
        existing = store.open(project_id)
        add_project_inputs(existing, project)
        project = existing
    else:
        store.create(project_id or 'experiment-' + uuid4().hex, project=project)
    if tables:
        pin_inputs(store, project.name, directory=Path(tables))
    for key, ref in required.items():
        store.put_artifact_file(project.name, supplied[key], role=ref.role,
                                media_type=ref.media_type, expected_reference=ref)
    folder = store.project_path(project.name)
    directory = folder / 'runs' / 'calculation'
    directory.mkdir(exist_ok=True)
    with MissionPlanner(project, artifact_store=store, run_directory=directory) as planner:
        result = calculate(planner, project)
        def materialize(item):
            return planner.materialize(item) if getattr(item, 'payload_refs', None) else item
        result = tuple(map(materialize, result)) if isinstance(result, tuple) else materialize(result)
    store.save(project.name, project)
    print(folder)
    return result
