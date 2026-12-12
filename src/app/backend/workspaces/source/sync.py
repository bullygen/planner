"""Synchronize a Python draft and its project declaration in one Git edit."""

import json
from functools import cache

import libcst as cst

from aps_app.projects.code.embedded import declaration, module, replace
from aps_app.projects.code.preparation.parameters import parse as parameters
from aps_app.projects.code.project_manifest import MANIFEST, declared_paths, manifest, symbol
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


def _manifest_changes(previous, old, changes):
    if len(changes) > 32:
        return changes
    for name, value in changes.items():
        file_path(name)
        if value is not None:
            text_file(value)

    def sidecar(desc):
        return {**changes, MANIFEST: json.dumps(desc, ensure_ascii=False, indent=2) + '\n'}

    try:
        if MANIFEST not in previous and MANIFEST not in changes:
            candidates = []
            for path, text in changes.items():
                if path.endswith('.py'):
                    found = declaration(text)
                    if found and symbol(found[3]['entrypoint'])[0] == path:
                        candidates.append(found[3])
            return sidecar(candidates[0]) if len(candidates) == 1 else changes
        raw = changes[MANIFEST] if MANIFEST in changes else old(MANIFEST)
        if raw is None:
            return changes
        desc = manifest(raw)
        path = symbol(desc['entrypoint'])[0]
        program_path = symbol(desc['sections']['program']['symbol'])[0]
        if not {path, MANIFEST, program_path}.intersection(changes):
            return changes
        old_source = old(path)
        text = changes.get(path, old_source)
        found = declaration(text)
        if not found or found[3] == desc:
            if (program_path in changes and changes[program_path] is not None and old(program_path)
                    and MANIFEST not in changes):
                before = lookup_bindings(old(program_path), desc)
                after = lookup_bindings(changes[program_path], desc)
                changed = False
                for alias, row in desc['sections']['program']['inputs'].items():
                    if before.get(alias) == row['entity'] and after.get(alias) and after[alias] != before[alias]:
                        row['entity'] = after[alias]
                        changed = True
                if changed:
                    return {**sidecar(desc), **({path: replace(text, desc)} if found else {})}
            return changes
        prior = declaration(old_source)
        before = old(MANIFEST)
        side_changed = MANIFEST in changes and (not before or manifest(before) != desc)
        py_changed = path in changes and (not prior or prior[3] != found[3])
        if py_changed and not side_changed and symbol(found[3]['entrypoint'])[0] == path:
            return sidecar(found[3])
        if side_changed and not py_changed:
            return {**changes, path: replace(text, desc)}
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

    edits = _manifest_changes(previous, old, changes)
    if not head or not any(isinstance(path, str) and path.endswith('.py') for path in edits):
        return edits
    if MANIFEST not in previous or edits.get(MANIFEST, '') is None:
        return edits
    try:
        prior_description = manifest(old(MANIFEST))
        current = manifest(edits[MANIFEST]) if MANIFEST in edits else prior_description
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
            return {**edits, **{path: value for path, value in renamed.files.items() if value != files[path]},
                    MANIFEST: json.dumps(renamed.manifest, ensure_ascii=False, indent=2) + '\n'}
    except PlannerError:
        # Saving an incomplete program must retain the draft; validation diagnoses it on apply.
        pass
    return edits
