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


def run_program(main, make_project, manifest, *, file_arguments=None, exclude_refs=(), prepared=None):
    """Run the program in the shell or prepare exactly the same project for the board.

    file_arguments maps function arguments to the names of files declared for preparation.
    exclude_refs names inputs, such as a study packet, which are passed as files only.
    prepared can return binding and collection overrides for programs with editable generators.
    """
    context = preparation_context()
    if context is None:
        return main()
    options = json.loads(context['argv'][1]) if len(context['argv']) == 2 else {}
    if not isinstance(options, dict):
        raise PlannerError('SOURCE_INPUT_CONTEXT', 'Параметры подготовки должны быть JSON-объектом')
    references = {key: value for key, value in context.get('input_refs', {}).items() if key not in exclude_refs}
    if references:
        options['file_refs'] = references
    for argument, key in (file_arguments or {}).items():
        if key in context.get('inputs', {}):
            options[argument] = context['inputs'][key]
    project = make_project(**options)
    from planner.program_source import program_bindings
    bindings = program_bindings(manifest)
    collections = None
    if prepared is not None:
        extra, collections = prepared(project)
        bindings.update(extra)
    write_prepared_inputs(project, context, bindings, collections=collections)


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


def run_local_experiment(inputs, calculate, argv=None):
    """Run an exported calculation with the local planner and the user's own scientific files."""
    import argparse
    from tempfile import TemporaryDirectory
    from uuid import uuid4

    from planner import MissionPlanner
    from planner.domain.jobs import artifact_references
    from planner.storage.local_project_store import ProjectStore

    parser = argparse.ArgumentParser(description='Выполнить расчёт на локальной установке planner')
    parser.add_argument('--data-root', type=Path, help='Сохранить входы и результаты в новом проекте')
    parser.add_argument('--soap-files', type=Path, help='Каталог Files с таблицами SOAP')
    parser.add_argument('--ephemeris', type=Path, help='Файл эфемериды JPL из постановки')
    parser.add_argument('--eop', type=Path, help='Таблица C04 и каталог остальных таблиц ARIADNA')
    parser.add_argument('--input', type=Path, action='append', default=[], help='Другой файл, указанный в мире')
    options = parser.parse_args(argv)
    sources = options.input
    if options.ephemeris or options.eop:
        from planner.plugins.science.astrometry.ariadna_inputs import CATALOGUES
        if not options.eop:
            import ariadna_data
            options.eop = ariadna_data.catalogue_directory() / 'EOPC04_14_IAU2000_62-now.cat'
        sources.extend([options.eop, *(options.eop.parent / name for name in CATALOGUES)])
        if options.ephemeris:
            sources.append(options.ephemeris)
    from planner.plugins.twin.spacecraft.soap_storage import catalogue_root, pin_inputs, requires_soap
    snapshot = inputs.to_dict()
    tables = options.soap_files
    if requires_soap(snapshot) and tables is None:
        tables = catalogue_root(options.data_root) / 'Files'
        if not tables.is_dir():
            tables = catalogue_root() / 'Files'
    if tables is not None and not tables.is_dir():
        parser.error('Укажите --soap-files с каталогом Files установленного SOAP')
    required = {ref.sha256: ref for ref in artifact_references(snapshot)}
    from planner.storage.local_project_store import file_digest
    supplied = {file_digest(path): path for path in sources}
    if missing := required.keys() - supplied.keys():
        parser.error('Укажите --ephemeris, --eop или --input для файлов ' +
                     ', '.join(required[key].name for key in sorted(missing)))
    with TemporaryDirectory() as temporary:
        store = ProjectStore(options.data_root or temporary)
        project = store.create('experiment-' + uuid4().hex)
        if tables is not None:
            pin_inputs(store, project.name, directory=tables)
        for key, ref in required.items():
            store.put_artifact_file(project.name, supplied[key], role=ref.role,
                                    media_type=ref.media_type, expected_reference=ref)
        add_project_inputs(project, inputs)
        directory = store.project_path(project.name) / 'runs' / 'calculation'
        directory.mkdir()
        with MissionPlanner(project, artifact_store=store, run_directory=directory) as planner:
            result = calculate(planner, project)
            def materialize(item):
                return planner.materialize(item) if getattr(item, 'payload_refs', None) else item
            result = tuple(map(materialize, result)) if isinstance(result, tuple) else materialize(result)
        if options.data_root:
            store.save(project.name, project)
            print(store.project_path(project.name))
        return result
