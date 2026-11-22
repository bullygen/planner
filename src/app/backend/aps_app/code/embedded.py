"""Synchronize an optional literal PROJECT_CODE with the workspace manifest in the same Git edit."""
from collections import Counter
import json

import libcst as cst

from aps_app.code.managed import comments, literal, patch_literal
from aps_app.workspaces.git import file_path, text_file
from planner.errors import PlannerError


def declaration(text):
    if not isinstance(text, str) or 'PROJECT_CODE' not in text:
        return None
    from aps_app.code.project_source import FORMAT, manifest, module
    mod = module(text)
    found = []
    assignments = 0
    for line in mod.body:
        if not isinstance(line, cst.SimpleStatementLine):
            continue
        for stmt in line.body:
            if (isinstance(stmt, cst.Assign) and len(stmt.targets) == 1
                    and isinstance(stmt.targets[0].target, cst.Name) and stmt.targets[0].target.value == 'PROJECT_CODE'):
                assignments += 1
                if not isinstance(stmt.value, cst.Dict):
                    continue
                if not any(isinstance(item, cst.DictElement) and isinstance(item.key, cst.SimpleString)
                           and item.key.evaluated_value == 'format_id' and isinstance(item.value, cst.SimpleString)
                           and item.value.evaluated_value == FORMAT for item in stmt.value.elements):
                    continue
                value = literal(stmt.value)
                if isinstance(value, dict) and value.get('format_id') == FORMAT:
                    found.append((mod, line, stmt, manifest(value)))
    if found and assignments != 1:
        raise PlannerError('PROJECT_MANIFEST_CONFLICT', 'Нужна одна декларация PROJECT_CODE')
    return found[0] if found else None


def replace(text, description):
    found = declaration(text)
    if not found or found[3] == description:
        return text
    mod, line, assignment, _ = found
    value = patch_literal(assignment.value, description, keep_key_order=True)
    missing = Counter(comments(assignment.value)) - Counter(comments(value))
    preserved = [cst.EmptyLine(comment=cst.Comment(c)) for c, n in missing.items() for _ in range(n)]
    updated = line.with_changes(leading_lines=(*line.leading_lines, *preserved),
        body=[stmt.with_changes(value=value) if stmt is assignment else stmt for stmt in line.body])
    return mod.deep_replace(line, updated).code


def check(description, files):
    from aps_app.code.project_source import symbol
    entry = symbol(description['entrypoint'])[0]
    found = declaration(files.get(entry))
    if found and found[3] != description:
        raise PlannerError('PROJECT_MANIFEST_CONFLICT', 'PROJECT_CODE и aps-project.json расходятся')


def lookup_bindings(text, description):
    """Read direct object bindings before the declared region, leaving later user code untouched."""
    from aps_app.code.project_source import _get_item, function, module, symbol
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


def _manifest_changes(repo, head, changes):
    from aps_app.code.project_source import MANIFEST, manifest, symbol
    if not isinstance(changes, dict) or not 1 <= len(changes) <= 32:
        return changes
    for name, value in changes.items():
        file_path(name)
        if value is not None:
            text_file(value)
    previous = repo.files(head)

    def old(path):
        return repo.content(head, path) if path in previous else None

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
                for alias, row in desc['sections']['program']['inputs'].items():
                    if before.get(alias) == row['entity'] and after.get(alias) and after[alias] != before[alias]:
                        row['entity'] = after[alias]
                if desc != manifest(raw):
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
    from aps_app.code.parameters import parse as parameters
    from aps_app.code.project_source import MANIFEST, manifest, parse, rebind, source_paths, symbol

    edits = _manifest_changes(repo, head, changes)
    if not head or not isinstance(edits, dict) or not any(isinstance(path, str) and path.endswith('.py') for path in edits):
        return edits
    previous = repo.files(head)
    if MANIFEST not in previous or edits.get(MANIFEST, '') is None:
        return edits
    try:
        old_manifest = repo.content(head, MANIFEST)
        old = manifest(old_manifest)
        current = manifest(edits.get(MANIFEST, old_manifest))
        inputs = current['sections']['program']['inputs']
        aliases = {}
        paths = set()
        for key, spec in current.get('parameters', {}).items():
            path = symbol(spec['symbol'])[0]
            if edits.get(path) is None or path not in previous or spec != old.get('parameters', {}).get(key):
                continue
            targets = {target['binding'] for target in spec.get('targets', []) if target['path'] == ['name']}
            for alias, binding in inputs.items():
                if binding != old['sections']['program']['inputs'].get(alias):
                    continue  # An explicit edit of the binding takes precedence.
                owner = binding.get('prepared')
                if owner and key not in current['generators'][owner['generator']]['parameters']:
                    continue
                if (owner['binding'] if owner else alias) in targets:
                    aliases.setdefault(key, []).append(alias)
                    paths.add(path)
        if not aliases:
            return edits
        before = {path: repo.content(head, path) for path in paths}
        _, prior = parameters(old, before, selected=aliases)
        _, edited = parameters(current, {path: edits[path] for path in paths}, selected=aliases)
        updates = {}
        for key, affected in aliases.items():
            name = edited[key]['value']
            for alias in affected:
                if isinstance(name, str) and name and inputs[alias]['entity'] == prior[key]['value'] and name != prior[key]['value']:
                    updates[alias] = name
        if updates:
            files = {path: edits[path] if path in edits else repo.content(head, path) for path in source_paths(current)}
            parsed = parse(current, files)
            renamed = rebind(parsed, {**parsed.bindings, **updates})
            return {**edits, **{path: value for path, value in renamed.files.items() if value != files[path]},
                    MANIFEST: json.dumps(renamed.manifest, ensure_ascii=False, indent=2) + '\n'}
    except PlannerError:
        # Saving an incomplete program must retain the draft; validation diagnoses it on apply.
        pass
    return edits
