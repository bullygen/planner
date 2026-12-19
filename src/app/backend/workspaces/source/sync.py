"""Synchronize a Python draft and its project declaration in one Git edit."""

from functools import cache

import libcst as cst

from aps_app.projects.code.embedded import module, read_manifest, replace
from aps_app.projects.code.preparation.parameters import parse as parameters
from aps_app.projects.code.project_manifest import declared_paths, symbol
from aps_app.projects.code.project_source import _get_item, function, parse, rebind
from aps_app.workspaces.source.git import file_path, text_file
from planner.errors import PlannerError


def lookup_bindings(text, description):
    """Read direct object bindings before the declared region, leaving later user code untouched."""
    role = description['sections']['program']
    _, name = symbol(role['symbol'])
    fn = function(module(text), name)
    result = {}
    if not isinstance(fn.body, cst.IndentedBlock):
        return result
    for line in fn.body.body:
        if any(trivia.comment and trivia.comment.value.startswith('# aps:region ') for trivia in line.leading_lines):
            break
        if isinstance(line, cst.SimpleStatementLine):
            for stmt in line.body:
                if isinstance(stmt, cst.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0].target, cst.Name):
                    alias = stmt.targets[0].target.value
                    if alias in role['inputs']:
                        result[alias] = _get_item(stmt.value, role['project_parameter'])
    return result


def _sync_lookups(previous, old, changes):
    if len(changes) > 32:
        return changes
    for name, value in changes.items():
        file_path(name)
        if value is not None:
            text_file(value)

    try:
        def content(name):
            return changes[name] if name in changes else old(name)

        # In a regular run_experiment() bindings already come from project.get_item().
        if 'PROJECT_CODE' not in (content('main.py') or ''):
            return changes
        desc = read_manifest(previous.keys() | changes.keys(), content)
        if not desc:
            return changes
        role = desc['sections']['program']
        path = symbol(role['symbol'])[0]
        if changes.get(path) is None or not old(path):
            return changes
        before = lookup_bindings(old(path), desc)
        after = lookup_bindings(changes[path], desc)
        changed = False
        for alias, row in role['inputs'].items():
            if before.get(alias) == row['entity'] and after.get(alias) and after[alias] != before[alias]:
                row['entity'] = after[alias]
                changed = True
        if changed:
            return {**changes, 'main.py': replace(content('main.py'), desc)}
    except PlannerError:
        # Keep the exact draft. The ordinary validation boundary diagnoses it before publication.
        pass
    return changes


def synchronized_changes(repo, head, changes):
    """Keep declared version parameters and their managed input lookups in one Git edit."""
    if not isinstance(changes, dict) or not changes:
        return changes
    previous = repo.files(head)

    # This cache belongs to one immutable Git revision and lasts for one edit.
    @cache
    def old(path):
        return repo.content(head, path) if path in previous else None

    edits = _sync_lookups(previous, old, changes)
    if not head or not any(isinstance(path, str) and path.endswith('.py') for path in edits):
        return edits
    if edits.get('main.py', '') is None or 'PROJECT_CODE' not in (old('main.py') or ''):
        return edits
    try:
        prior_description = read_manifest(previous, old)
        if not prior_description or not prior_description.get('parameters'):
            return edits
        current = read_manifest(previous.keys() | edits.keys(), lambda name: edits[name] if name in edits else old(name))
        if not current:
            return edits
        inputs = current['sections']['program']['inputs']
        aliases = {}
        paths = set()
        for key, spec in current.get('parameters', {}).items():
            path = symbol(spec['symbol'])[0]
            if edits.get(path) is None or path not in previous or spec != prior_description.get('parameters', {}).get(key):
                continue
            targets = {target['binding'] for target in spec.get('targets', []) if target['path'] == ['name']}
            for alias, binding in inputs.items():
                if binding != prior_description['sections']['program']['inputs'].get(alias):
                    continue  # An explicit edit of the binding takes precedence.
                owner = binding.get('prepared')
                if owner and key not in current['generators'][owner['generator']]['parameters']:
                    continue
                if (owner['binding'] if owner else alias) in targets:
                    aliases.setdefault(key, []).append(alias)
                    paths.add(path)
        if not aliases:
            return edits
        before = {path: old(path) for path in paths}
        _, prior = parameters(prior_description, before, selected=aliases)
        _, edited = parameters(current, {path: edits[path] for path in paths}, selected=aliases)
        updates = {}
        for key, affected in aliases.items():
            name = edited[key]['value']
            for alias in affected:
                if isinstance(name, str) and name and inputs[alias]['entity'] == prior[key]['value'] and name != prior[key]['value']:
                    updates[alias] = name
        if updates:
            files = {path: edits[path] if path in edits else old(path) for path in declared_paths(current)}
            parsed = parse(current, files)
            renamed = rebind(parsed, {**parsed.bindings, **updates})
            result = {**edits, **{path: value for path, value in renamed.files.items() if value != files[path]}}
            return result
    except PlannerError:
        # Saving an incomplete program must retain the draft; validation diagnoses it on apply.
        pass
    return edits
