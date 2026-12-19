"""Check the project inputs against the source and parameters that produced them."""

import json

from aps_app.projects.code.preparation.collection_overrides import load_bases
from aps_app.projects.code.preparation.generators import matches_generator, parameter_ids, selected
from aps_app.projects.code.preparation.input_versions import verify as verify_versions
from aps_app.projects.code.preparation.parameters import parse, verify_snapshot
from aps_app.projects.code.physical_sources import verify_worlds
from aps_app.projects.code.embedded import read_manifest
from aps_app.projects.code.preparation.source import signature
from aps_app.projects.code.project_manifest import check_bundle_sources, declared_paths, generator_error
from aps_app.scripts.spec import load_bundle
from planner.domain import ArtifactRef
from planner.domain.content import digest
from planner.errors import PlannerError


def _contract(origin):
    fields = {'symbol', 'title', 'unit', 'targets', 'overrides'}
    return {key: {k: v for k, v in spec.items() if k in fields}
            for key, spec in origin.get('parameters', {}).items()}


def _verify_values(store, project, snapshot, origin, entries, **details):
    verify_snapshot(entries, snapshot.to_dict()['items'].values(), origin['bindings'],
                    collections=load_bases(store, project, origin))
    if any(digest(row['value']) != digest(origin['parameters'][key]['value']) for key, row in entries.items()):
        raise PlannerError('SOURCE_PARAMETER_MISMATCH', 'Параметры генератора изменены; нужен новый снимок', **details)


def _sources(store, project, origin, *, required):
    bundle = load_bundle(store, project, origin['code_ref'])
    def code(path):
        return store.read_artifact(project, ArtifactRef.from_dict(bundle['files'][path])).decode('utf-8')

    original = read_manifest(bundle['files'], code)
    if original is None:
        if required:
            generator_error('В коде подготовки отсутствует объявление проекта')
        return None
    check_bundle_sources(original, bundle)
    return original, {path: code(path) for path in declared_paths(original)}


def verify_bound_inputs(service, project, revision, snapshot, description, files, bindings, *, connection):
    """Check declared generators or a single prepared set of inputs."""
    verify_versions(description, files, snapshot)
    if description.get('physical_worlds'):
        verify_worlds(description, files, bindings, snapshot)
    else:
        from aps_app.projects.code.preparation.direct_models import verify
        verify(description, files, bindings, snapshot)
    if 'generators' not in description:
        # A program which only consumes published inputs need not own their builders.
        if not bindings or not (description.get('parameters') or
                                {'inputs', 'world', 'goals', 'project'} & description['sections'].keys()):
            return
        references = json.loads(revision['prepared_refs'])
        origins = {name: json.loads(service.store.read_artifact(project, ArtifactRef.from_dict(references[name])))
                   for name in sorted(set(bindings.values()) & references.keys())}
        _verify_project(service.store, project, snapshot, description, files, origins)
        return

    references = json.loads(revision['prepared_refs'])
    requested = [(bindings[alias], row['prepared']) for alias, row in description['sections']['program']['inputs'].items()
                 if 'prepared' in row]
    packaged = [(name, owner) for name, owner in requested if name not in references]
    if packaged:
        from aps_app.projects.inputs.scenarios import verify_packaged_inputs
        verify_packaged_inputs(service, connection, project, snapshot, description, files, packaged)
    entries, seen = None, set()
    for name, owner in requested:
        if name not in references:
            continue
        origin = json.loads(service.store.read_artifact(project, ArtifactRef.from_dict(references[name])))
        identity = owner['generator']
        if origin.get('generator_id') != identity or origin.get('bindings', {}).get(owner['binding']) != name:
            raise PlannerError('SOURCE_GENERATOR_MISMATCH', 'Снимок создан другим генератором или выходом', object_name=name)
        key = (origin['job_id'], identity)
        if key in seen:
            continue
        seen.add(key)
        original, old_files = _sources(service.store, project, origin, required=True)
        if selected(original, origin['entrypoint']) != identity:
            raise PlannerError('SOURCE_GENERATOR_MISMATCH', 'Точка входа происхождения не совпадает с генератором')
        expected_execution = description['generators'][identity].get('execution')
        if expected_execution is not None and digest(expected_execution) != digest(origin.get('execution')):
            raise PlannerError('SOURCE_GENERATOR_EXECUTION_STALE', 'Входы или окружение генератора изменились; нужен новый снимок', generator=identity)
        ids = parameter_ids(description, identity)
        if {key: description['parameters'][key] for key in ids} != _contract(origin):
            raise PlannerError('SOURCE_PARAMETER_CONTRACT_CHANGED', 'Изменён контракт параметров генератора', generator=identity)
        if entries is None:
            _, entries = parse(description, files)
        _verify_values(service.store, project, snapshot, origin, {key: entries[key] for key in ids}, generator=identity)
        if not matches_generator(description, files, original, old_files, identity):
            raise PlannerError('SOURCE_PREPARATION_STALE', 'Код генератора изменился; подготовьте новый снимок', generator=identity, object_name=name)


def _verify_project(store, project, snapshot, description, files, origins):
    if description.get('parameters'):
        _, entries = parse(description, files)
        matched = [origin for origin in origins.values() if _contract(origin) == description['parameters']]
        if not matched:
            raise PlannerError('SOURCE_PARAMETER_PREPARATION_REQUIRED', 'Для объявленных параметров нет соответствующего подготовленного входа')
        for origin in matched:
            _verify_values(store, project, snapshot, origin, entries)
    current, checked = None, set()
    for name, origin in origins.items():
        identity = origin['code_ref']['sha256']
        if identity in checked:
            continue
        checked.add(identity)
        source = _sources(store, project, origin, required=False)
        if source is None:
            continue
        previous = signature(*source)
        current = current or signature(description, files)
        if current != previous:
            changed = sorted(path for path in set(current['files']) | set(previous['files'])
                             if current['files'].get(path) != previous['files'].get(path))
            raise PlannerError('SOURCE_PREPARATION_STALE',
                'Код подготовки изменился; выполните новое задание и примите новый снимок',
                object_name=name, job_id=origin['job_id'], files=changed,
                manifest_changed=current['manifest_hash'] != previous['manifest_hash'])
