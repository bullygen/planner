"""Three-way source comparison using Git, with no user code or hooks executed."""

import json
import tempfile
from pathlib import Path

from aps_app.projects.code.managed import source_hash
from aps_app.projects.code.storage import source_identity
from aps_app.workspaces.source.git import file_path, text_file
from planner.errors import PlannerError


def projection_hash(source):
    return source.get('bundle_hash', source['source_hash'])


def source_files(source):
    if source['format_id'] == 'aps-project-source-2.0':
        return {**source['files'], 'aps-project.json': json.dumps(source['manifest'], ensure_ascii=False, sort_keys=True, indent=2) + '\n'}
    return {'workflow.py': source['source_text']}


def canonical_manifest(text):
    if text is None:
        return None
    try:
        from aps_app.projects.code.project_source import manifest
        return json.dumps(manifest(text), ensure_ascii=False, sort_keys=True, indent=2) + '\n'
    except PlannerError:
        return text  # Invalid local drafts must remain recoverable and visible.


def merge_file(repository, path, base, local, incoming):
    """Retain exact local text on no-op; Git handles nonoverlapping text edits."""
    raw_local = local
    if path == 'aps-project.json':
        base, local, incoming = map(canonical_manifest, (base, local, incoming))
    if local == incoming or incoming == base:
        return {'text': raw_local, 'conflict': False}
    if local == base:
        return {'text': incoming, 'conflict': False}
    if base is None or local is None or incoming is None:
        return {'text': raw_local, 'conflict': True}  # add/add or modify/delete
    with tempfile.TemporaryDirectory(prefix='source-merge-', dir=repository.directory.parent) as temporary:
        paths = [Path(temporary) / name for name in ('local', 'base', 'incoming')]
        for target, text in zip(paths, (local, base, incoming), strict=True):
            target.write_text(text, encoding='utf-8', newline='')
        code, text = repository.command('merge-file', '--stdout', '--diff3',
            '-L', 'workspace', '-L', 'accepted-base', '-L', 'graph', *(str(path) for path in paths), allowed=tuple(range(128)))
    text_file(text)
    return {'text': text, 'conflict': code != 0}


def compare(repository, commit, base, incoming):
    if base['format_id'] != incoming['format_id']:
        raise PlannerError('SOURCE_MERGE_FORMAT', 'Сначала явно согласуйте разные форматы исходника')
    original, target = source_files(base), source_files(incoming)
    current = repository.files(commit)
    if ('aps-project.json' in current) != (base['format_id'] == 'aps-project-source-2.0'):
        raise PlannerError('SOURCE_MERGE_FORMAT', 'Локальный проект меняет формат исходника; согласуйте миграцию явно')
    if base['format_id'] == 'aps-project-source-2.0' and source_identity(base) != source_identity(incoming):
        from aps_app.projects.code.project_source import manifest
        try:
            local_manifest = manifest(repository.content(commit, 'aps-project.json'))
        except PlannerError:
            local_manifest = None
        if local_manifest:
            selected = local_manifest['sections']['program']; original_scope = base['manifest']['sections']['program']
            if selected['symbol'] != original_scope['symbol'] or 'region' in selected and selected['region'] != original_scope['region']:
                raise PlannerError('SOURCE_MERGE_SCOPE', 'Локально изменена функция/регион проекции; сначала согласуйте эту границу')
    files = {}
    for path in sorted(original.keys() | target.keys()):
        file_path(path)
        local = repository.content(commit, path) if path in current else None
        result = merge_file(repository, path, original.get(path), local, target.get(path))
        files[path] = {'base': original.get(path), 'local': local, 'incoming': target.get(path),
                       'merged': result['text'], 'conflict': result['conflict']}
    return files


def summary(document):
    files = {path: {'conflict': row['conflict'], 'deleted': row['merged'] is None,
        'changed': row['merged'] != row['local'],
        'hashes': {key: source_hash(row[key]) if row[key] is not None else None for key in ('base', 'local', 'incoming', 'merged')}}
        for path, row in document['files'].items()}
    return {key: document[key] for key in ('version', 'code_commit', 'base_revision', 'base_graph', 'target_revision', 'target_graph')} | {
        'status': 'conflicted' if any(row['conflict'] for row in files.values()) else 'ready', 'files': files}
