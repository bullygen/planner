"""Compare a prepared snapshot's pinned source with the explicitly declared project.

The selected MissionPlanner region belongs to execution, not input preparation.
Everything outside it is conservatively treated as a preparation dependency.
No import graph inference or execution of user Python happens here.
"""

import json

from aps_app.code.managed import source_hash
from aps_app.code.project_source import manifest, parse, source_paths
from aps_app.scripts.spec import load_bundle
from planner.domain import ArtifactRef
from planner.errors import PlannerError
from planner.domain.content import digest


def check_bundle_sources(description, bundle):
    declared = set(source_paths(description))
    missing = sorted(declared - set(bundle['files']))
    explicit_data = any('data_files' in row or 'execution' in row for row in description.get('generators', {}).values())
    untracked = sorted(path for path in bundle['files'] if path not in declared and path != 'aps-project.json'
                       and (path.endswith('.py') or explicit_data))
    if untracked or missing:
        raise PlannerError('SOURCE_PREPARATION_DEPENDENCY',
            'Объявленные исходники проекта должны совпадать с Python-файлами задания подготовки',
            undeclared=untracked, missing=missing)


def signature(description, files):
    description = manifest(description)
    selected = {path: files[path] for path in source_paths(description)}
    program = description['sections']['program']
    mode = 'whole_files'
    # Unsupported programs may still prepare snapshots, but cannot claim that
    # an unrecognised range is independent of preparation.
    try:
        parsed = parse(description, selected)
    except PlannerError:
        pass
    else:
        from aps_app.code.embedded import declaration
        from aps_app.code.project_source import symbol
        from libcst.metadata import MetadataWrapper, PositionProvider
        entry = symbol(description['entrypoint'])[0]
        ranges = {parsed.path: [(*parsed.bounds, '# aps:execution-region\n')]}
        found = declaration(selected[entry])
        if found:
            module, line, _, _ = found
            span = MetadataWrapper(module, unsafe_skip_copy=True).resolve(PositionProvider)[line]
            ranges.setdefault(entry, []).append((span.start.line, span.end.line, '# aps:project-manifest\n'))
        for path, owned in ranges.items():
            lines = selected[path].splitlines(keepends=True)
            for start, end, marker in sorted(owned, reverse=True):
                lines[start - 1:end] = [marker]
            selected[path] = ''.join(lines)
        mode = 'selected_region'
    # Graph names, profiles and metadata change execution, not the builder.
    # Input lookups outside the region remain in the source hash.
    description['sections']['program'] = {key: program[key] for key in
        ('symbol', 'planner_parameter', 'project_parameter')}
    worlds = description.pop('physical_worlds', {})
    if worlds:
        # The input generator runs its independent baseline; the interactive program loads the authored worlds.
        from aps_app.code.physical_sources import original_builder
        from aps_app.code.project_source import symbol
        project_path = symbol(description['sections']['project']['symbol'])[0]
        selected[project_path] = original_builder(selected[project_path],worlds.values())
        for stem in worlds.values():
            selected.pop(stem+'.py', None)
            selected.pop(stem+'_inputs.json', None)
    return {'format_id': 'aps-preparation-source-1.0', 'mode': mode,
            'manifest_hash': digest(description),
            'files': {path: source_hash(text) for path, text in selected.items()}}


def verify_bound_sources(service, project, revision, description, files, bindings):
    # A program which only consumes published inputs need not own their builders.
    if not bindings or not (description.get('parameters') or any(role in description['sections']
            for role in ('inputs', 'world', 'goals', 'project'))):
        return
    references = json.loads(revision['prepared_refs'])
    current, checked = None, set()
    for name in sorted(set(bindings.values())):
        if name not in references:
            continue
        origin = json.loads(service.store.read_artifact(project, ArtifactRef.from_dict(references[name])))
        identity = origin['code_ref']['sha256']
        if identity in checked:
            continue
        checked.add(identity)
        bundle = load_bundle(service.store, project, origin['code_ref'])
        if 'aps-project.json' not in bundle['files']:
            continue
        def code(path):
            if path not in bundle['files']:
                raise PlannerError('SOURCE_PREPARATION_STALE', 'В коде подготовки отсутствует объявленная зависимость', path=path)
            return service.store.read_artifact(project, ArtifactRef.from_dict(bundle['files'][path])).decode('utf-8')
        original = manifest(code('aps-project.json'))
        check_bundle_sources(original, bundle)
        previous = signature(original, {path: code(path) for path in source_paths(original)})
        current = current or signature(description, files)
        if current != previous:
            changed = sorted(path for path in set(current['files']) | set(previous['files'])
                             if current['files'].get(path) != previous['files'].get(path))
            raise PlannerError('SOURCE_PREPARATION_STALE',
                'Код подготовки изменился; выполните новое задание и примите новый снимок',
                object_name=name, job_id=origin['job_id'], files=changed,
                manifest_changed=current['manifest_hash'] != previous['manifest_hash'])
