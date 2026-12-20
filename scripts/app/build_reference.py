"""Package current manuals and full tutorial sources without importing user code."""

import ast
import hashlib
import json
import os
import posixpath
import re
import shutil
import subprocess
from pathlib import Path
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[2]
DESTINATION = ROOT / 'src/app/backend/reference_data'
LINKS = re.compile(r'\[[^\]]*\]\(([^\s)]+)(?:\s+"[^"]*")?\)')


def project_digest(files):
    """Pin paths as well as contents, including the editable world and experiment."""
    hashes = {name: hashlib.sha256(raw).hexdigest() for name, raw in files.items()}
    return hashlib.sha256(json.dumps(hashes, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def project_paths(directory):
    if directory.is_symlink():
        raise RuntimeError('2461_BUILD_REFERENCE_SYMLINK: Reference project cannot be a symlink: ' + str(directory))
    paths = sorted(path for path in directory.iterdir() if path.name != '__pycache__')
    if not {'main.py', 'world.py'} <= {path.name for path in paths}:
        raise RuntimeError('2459_BUILD_REFERENCE_INCOMPLETE: Incomplete tutorial project: ' + str(directory))
    if any(path.is_symlink() or not path.is_file() or path.suffix != '.py' for path in paths):
        raise RuntimeError('2458_BUILD_REFERENCE_FILE: Expected regular Python project files: ' + str(directory))
    return paths


def source_files():
    paths = [ROOT / 'README.md', ROOT / 'LICENSE', ROOT / 'tutorials/README.md']
    docs = ROOT / 'docs'
    if (ROOT / '.git').exists():
        tracked = subprocess.check_output(['git', 'ls-files', '-z', '--', 'docs/*.md'], cwd=ROOT)
        manuals = (ROOT / os.fsdecode(name) for name in tracked.split(b'\0') if name)
    else:
        manuals = docs.rglob('*.md')
    for path in manuals:
        relative = path.relative_to(docs)
        if ('agents' in relative.parts or relative.parts[0] == 'personal'
                or relative.parts[1:3] in (('sources', 'project'), ('sources', 'articles'))):
            continue
        if path.is_file():
            paths.append(path)
    paths.extend((ROOT / 'tutorials').rglob('*.py'))
    for directory in (ROOT / 'tutorials/scenarios').glob('S[0-9][0-9]'):
        paths.extend(project_paths(directory))
    provider=ROOT/'external/learning/decision_transformer'
    paths.extend(provider/name for name in ('aps_decision_transformer.py','pyproject.toml','requirements-extra.lock'))
    return sorted(set(paths))


def resolve_link(source, uri, known):
    parsed = urlsplit(uri)
    if parsed.scheme or parsed.netloc:
        return {'kind': 'external' if parsed.scheme in {'https', 'http', 'mailto'} else 'unavailable', 'href': uri}
    target = posixpath.normpath(posixpath.join(posixpath.dirname(source), unquote(parsed.path))) if parsed.path else source
    if target.startswith(('docs/agents/', 'docs/personal/')):
        return {'kind': 'unavailable'}
    if target.endswith('/'):
        target += 'README.md'
    if target not in known and target + '/README.md' in known:
        target += '/README.md'
    if target not in known and target + '/main.py' in known:
        target += '/main.py'
    if target in known or target.startswith('src/planner/') and target.endswith('.py') and '..' not in target.split('/'):
        return {'kind': 'reference', 'id': target, 'fragment': unquote(parsed.fragment)}
    return {'kind': 'unavailable', 'id': target, 'fragment': unquote(parsed.fragment)}


def build():
    files = source_files()
    known = {path.relative_to(ROOT).as_posix() for path in files}
    records, payloads, projects = [], {}, {}
    for path in files:
        if path.is_symlink():
            raise RuntimeError('2461_BUILD_REFERENCE_SYMLINK: Reference sources cannot be symlinks: ' + str(path))
        raw = path.read_bytes()
        if len(raw) > 2 * 1024**2:
            raise RuntimeError('2460_BUILD_REFERENCE_SIZE: Reference source exceeds 2 MiB: ' + str(path))
        content = raw.decode('utf-8')
        identifier = path.relative_to(ROOT).as_posix()
        checksum = hashlib.sha256(raw).hexdigest()
        tutorial = identifier.startswith('tutorials/') and path.suffix == '.py'
        provider = identifier.startswith('external/')
        parent = path.parent.relative_to(ROOT).as_posix()
        if re.fullmatch(r'tutorials/scenarios/S[0-9]{2}', parent):
            projects.setdefault(parent, {})[path.name] = raw
        if path.suffix == '.py':
            tree = ast.parse(content, filename=identifier)
            description = ast.get_docstring(tree, clean=False) or path.stem
            title = description.splitlines()[0].strip()
            imports = sorted({node.module.split('.')[0] for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module}
                | {name.name.split('.')[0] for node in ast.walk(tree) if isinstance(node, ast.Import) for name in node.names})
        else:
            title = next((line.lstrip('# ').strip() for line in content.splitlines() if line.startswith('# ')), path.stem)
            description, imports = '', []
        kind = 'provider_source' if provider else 'tutorial' if tutorial else 'markdown'
        records.append({'id': identifier, 'title': title, 'kind': kind,
            'book': 'tutorials' if identifier.startswith('tutorials/') else 'planner' if provider or identifier.startswith('docs/planner/') else 'app',
            'sha256': checksum, 'size_bytes': len(raw), 'description': description, 'imports': imports,
            'payload': checksum + '.txt', 'links': {match.group(1): resolve_link(identifier, match.group(1), known)
                for match in LINKS.finditer(content)} if path.suffix=='.md' else {}})
        payloads[checksum + '.txt'] = raw
    checkout = (ROOT / '.git').exists()
    commit = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip() if checkout else os.environ.get('APS_BUILD_GIT_COMMIT')
    if not checkout and commit is not None and not re.fullmatch(r'[a-f0-9]{40}', commit):
        raise RuntimeError('2286_BUILD_COMMIT_INVALID: Invalid APS_BUILD_GIT_COMMIT in the reference snapshot')
    manifest = {'format_id': 'aps-reference-book-1.0',
        'source_commit': commit,
        'source_dirty': bool(subprocess.check_output(['git', 'status', '--porcelain', '--', 'README.md', 'LICENSE', 'docs', ':(exclude)docs/agents',
            'tutorials','external/learning/decision_transformer'], cwd=ROOT)) if checkout else None,
        'projects': {folder: {'files': sorted(group), 'digest': project_digest(group)}
                     for folder, group in projects.items()},
        'entries': records, 'excluded': ['temporary work notes', 'research archives and external scientific input files'],
        'tutorial_execution': 'not_run_by_packaging'}
    manifest['digest'] = hashlib.sha256(json.dumps(manifest, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    if DESTINATION.exists():
        shutil.rmtree(DESTINATION)
    DESTINATION.mkdir(parents=True)
    for name, raw in payloads.items():
        (DESTINATION / name).write_bytes(raw)
    (DESTINATION / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({'status': 'PASS', 'entries': len(records), 'tutorials': sum(row['kind'] == 'tutorial' for row in records),
        'source_bytes': sum(row['size_bytes'] for row in records), 'digest': manifest['digest']}))


if __name__ == '__main__':
    if 'aps-local-check-' not in Path('/proc/self/cgroup').read_text():
        raise SystemExit('2480_CHECK_GUARD_REQUIRED: Run through scripts/local_check.py')
    build()
