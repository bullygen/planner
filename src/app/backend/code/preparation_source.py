"""Compare a prepared snapshot's pinned source with the explicitly declared project.

The selected MissionPlanner region belongs to execution, not input preparation.
Everything outside it is conservatively treated as a preparation dependency.
No import graph inference or execution of user Python happens here.
"""

from aps_app.code.managed import source_hash
from aps_app.code.project_manifest import check_bundle_sources as check_bundle_sources, declared_paths, manifest, symbol
from aps_app.code.project_source import parse
from planner.errors import PlannerError
from planner.domain.content import digest


def signature(description, files):
    description = manifest(description)
    selected = {path: files[path] for path in declared_paths(description)}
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
        project_path = symbol(description['sections']['project']['symbol'])[0]
        selected[project_path] = original_builder(selected[project_path],worlds.values())
        for stem in worlds.values():
            selected.pop(stem+'.py', None)
            selected.pop(stem+'_inputs.json', None)
    return {'format_id': 'aps-preparation-source-1.0', 'mode': mode,
            'manifest_hash': digest(description),
            'files': {path: source_hash(text) for path, text in selected.items()}}
