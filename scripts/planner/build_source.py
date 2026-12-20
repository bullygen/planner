"""Происхождение сборки APS; standard library, без импортов научного пакета."""

import json
import hashlib
import os
from pathlib import Path
import re
import subprocess


def source_tree_hash(root):
    """Содержимое поставляемого кода; проверяет перенос паспорта через sdist."""
    root = Path(root)
    paths = [p for p in (root / 'src/planner').rglob('*') if p.is_file()
             and p.suffix in ('.py', '.cpp', '.json', '.js', '.css', '.html', '.cmake') and p.name != 'build-source.json']
    paths += [root / name for name in ('setup.py', 'pyproject.toml', 'scripts/planner/build_source.py') if (root / name).is_file()]
    hashes = {}
    for path in sorted(paths):
        with path.open('rb') as stream:
            hashes[str(path.relative_to(root))] = hashlib.file_digest(stream, 'sha256').hexdigest()
    return hashlib.sha256(json.dumps(hashes, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def build_source_metadata(root, *, declared_commit=None):
    """Прочитать свой checkout или revision, переданный fetch/build контейнером.

    Родительский Git не считается репозиторием пакета. Без .git и build argument
    версия честно остаётся unversioned; timestamps/пути/remote URL не сохраняются.
    """
    root = Path(root).resolve()
    declared = declared_commit if declared_commit is not None else os.environ.get('APS_BUILD_GIT_COMMIT', '')
    if declared and not re.fullmatch(r'(?:[0-9a-f]{40}|[0-9a-f]{64})', declared):
        raise ValueError('2286_BUILD_COMMIT_INVALID: APS_BUILD_GIT_COMMIT должен содержать полный Git commit')
    tree_hash = source_tree_hash(root)
    value = {'schema': 'aps-build-source-1.0', 'origin': 'unversioned', 'git_commit': None,
             'git_dirty': None, 'source_tree_sha256': tree_hash}
    # Пустой каталог .git от рабочего окружения не является Git checkout.
    if (root / '.git').is_file() or (root / '.git/HEAD').is_file():
        def git(*arguments):
            return subprocess.check_output(['git', '-C', str(root), *arguments], text=True,
                                           stderr=subprocess.PIPE, timeout=10).strip()
        commit = git('rev-parse', '--verify', 'HEAD')
        if not re.fullmatch(r'(?:[0-9a-f]{40}|[0-9a-f]{64})', commit):
            raise ValueError('2286_BUILD_COMMIT_INVALID: Git вернул некорректный commit')
        if declared and declared != commit:
            raise ValueError('2449_BUILD_COMMIT_MISMATCH: APS_BUILD_GIT_COMMIT не совпадает с checkout HEAD')
        value.update(origin='checkout', git_commit=commit,
                     git_dirty=bool(git('status', '--porcelain', '--untracked-files=normal')))
    elif declared:
        # .git исключён из build context. Источник значения — deploy fetch;
        # чистота checkout внутри самого builder здесь не наблюдается.
        value.update(origin='build_argument', git_commit=declared)
    else:
        saved = root / 'src/planner/build-source.json'
        if saved.is_file():
            previous = json.loads(saved.read_text())
            if (previous.get('schema') == value['schema'] and previous.get('source_tree_sha256') == tree_hash
                    and re.fullmatch(r'(?:[0-9a-f]{40}|[0-9a-f]{64})', previous.get('git_commit') or '')):
                value.update(origin='source_archive', git_commit=previous['git_commit'], git_dirty=previous.get('git_dirty'))
    return value


def write_build_source(root):
    """Сохранить детерминированный паспорт, который попадёт в wheel/sdist."""
    value = build_source_metadata(root)
    destination = Path(root) / 'src/planner/build-source.json'
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + '\n')
    return value
