"""Declared ownership of prepared inputs; execution remains an ordinary RunScript."""

from aps_app.code.project_manifest import check_bundle_sources, declared_paths, generator_error as fail, manifest, symbol
from planner.errors import PlannerError
from planner.domain.content import digest


def selected(description, entrypoint):
    if 'generators' not in description:
        return None
    matches = [key for key, row in description['generators'].items() if row['entrypoint'] == entrypoint]
    if len(matches) != 1:
        fail('Точка входа задания не соответствует объявленному генератору', entrypoint=entrypoint)
    return matches[0]


def parameter_ids(description, identity):
    if identity is None:
        return list(description.get('parameters', {}))
    if identity not in description.get('generators', {}):
        fail('Генератор снимка отсутствует в текущем manifest', generator=identity)
    return description['generators'][identity]['parameters']


def signature(description, files, identity):
    from aps_app.code.embedded import declaration
    from aps_app.code.preparation_source import signature as preparation_signature
    row = description['generators'][identity]
    paths = [*row['files'], *row.get('data_files', [])]
    prepared = preparation_signature(description, files)
    entry = symbol(description['entrypoint'])[0]
    embedded = entry in paths and declaration(files[entry]) is not None
    return {'generator': identity, 'contract': row,
            'parameters': {key: description['parameters'][key] for key in row['parameters']},
            **({'manifest':prepared['manifest_hash']} if embedded else {}),
            'files': {path: prepared['files'][path] for path in paths}}


def matches_generator(description, files, original, original_files, identity):
    """Compare the generator after restoring only accepted, explicitly authored world lookups."""
    if description.get('physical_worlds'):
        from aps_app.code.project_source import parse as parse_project, rebind
        accepted = original['sections']['program']['inputs']
        parsed = parse_project(description, files)
        names = {alias: accepted[alias]['entity'] if alias in accepted and alias in description['physical_worlds'] else name
                 for alias, name in parsed.bindings.items()}
        if names != parsed.bindings:
            restored = rebind(parsed, names)
            description, files = restored.manifest, restored.files
    return signature(description,files,identity) == signature(original,original_files,identity)


def verify(service, project, revision, snapshot, description, files, bindings, *, connection):
    import json
    from aps_app.code.parameters import parse, public, verify_snapshot
    from aps_app.scripts.spec import load_bundle
    from planner.domain import ArtifactRef
    references = json.loads(revision['prepared_refs'])
    inputs = description['sections']['program']['inputs']
    packaged = [(bindings[alias], spec['prepared']) for alias, spec in inputs.items()
                if 'prepared' in spec and bindings[alias] not in references]
    if packaged:
        from aps_app.projects.scenarios import verify_packaged_inputs
        verify_packaged_inputs(service, connection, project, snapshot, description, files, packaged)
    entries, seen = None, set()
    for alias, spec in description['sections']['program']['inputs'].items():
        owner = spec.get('prepared')
        if owner is None: continue
        name = bindings[alias]
        if name not in references:
            continue
        origin = json.loads(service.store.read_artifact(project, ArtifactRef.from_dict(references[name])))
        identity = owner['generator']
        if origin.get('generator_id') != identity or origin.get('bindings', {}).get(owner['binding']) != name:
            raise PlannerError('SOURCE_GENERATOR_MISMATCH', 'Снимок создан другим генератором или выходом', object_name=name)
        key = (origin['job_id'], identity)
        if key in seen: continue
        seen.add(key)
        bundle = load_bundle(service.store, project, origin['code_ref'])
        def code(path):
            if path not in bundle['files']:
                fail('В коде подготовки отсутствует объявленный файл', path=path)
            return service.store.read_artifact(project, ArtifactRef.from_dict(bundle['files'][path])).decode('utf-8')
        original = manifest(code('aps-project.json'))
        check_bundle_sources(original, bundle)
        if selected(original, origin['entrypoint']) != identity:
            raise PlannerError('SOURCE_GENERATOR_MISMATCH', 'Точка входа происхождения не совпадает с генератором')
        expected_execution = description['generators'][identity].get('execution')
        if expected_execution is not None and digest(expected_execution) != digest(origin.get('execution')):
            raise PlannerError('SOURCE_GENERATOR_EXECUTION_STALE', 'Входы или окружение генератора изменились; нужен новый снимок', generator=identity)
        ids = parameter_ids(description, identity)
        declared = {key: description.get('parameters', {})[key] for key in ids}
        previous = {key: {field: value for field, value in row.items() if field in {'symbol', 'title', 'unit', 'targets', 'overrides'}}
                    for key, row in origin.get('parameters', {}).items()}
        if declared != previous:
            raise PlannerError('SOURCE_PARAMETER_CONTRACT_CHANGED', 'Изменён контракт параметров генератора', generator=identity)
        if entries is None: entries = public(parse(description, files)[1])
        current = {key: entries[key] for key in ids}
        from aps_app.code.collection_overrides import load_bases
        verify_snapshot(current, list(snapshot.to_dict()['items'].values()), origin['bindings'], collections=load_bases(service.store, project, origin))
        if any(digest(row['value']) != digest(origin['parameters'][key]['value']) for key, row in current.items()):
            raise PlannerError('SOURCE_PARAMETER_MISMATCH', 'Параметры генератора изменены; нужен новый снимок', generator=identity)
        old_files = {path: code(path) for path in declared_paths(original)}
        if not matches_generator(description, files, original, old_files, identity):
            raise PlannerError('SOURCE_PREPARATION_STALE', 'Код генератора изменился; подготовьте новый снимок', generator=identity, object_name=name)
