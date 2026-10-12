"""Общее происхождение установленного приложения; без знания сценариев."""

import json
from importlib.resources import files
from pathlib import Path
import re
import subprocess

from mission_planner.errors import PlannerError


def source_version():
    """Вернуть Git revision checkout либо зафиксированный паспорт wheel.

    Runtime environment не может подменить build revision. Для editable checkout
    свежий HEAD/dirty читается заново, а hashes исполняемых модулей записывает
    software_manifest независимо от состояния Git.
    """
    root = Path(__file__).resolve().parents[3]
    checkout = (root / '.git').is_file() or (root / '.git/HEAD').is_file()
    if checkout and (root / 'src/mission_planner').resolve() == Path(__file__).resolve().parents[1]:
        try:
            def git(*arguments):
                return subprocess.check_output(['git', '-C', str(root), *arguments], text=True,
                                               stderr=subprocess.PIPE, timeout=10).strip()
            value = {'schema': 'aps-build-source-1.0', 'origin': 'checkout',
                     'git_commit': git('rev-parse', '--verify', 'HEAD'),
                     'git_dirty': bool(git('status', '--porcelain', '--untracked-files=normal'))}
        except (OSError, subprocess.SubprocessError) as error:
            raise PlannerError('SOURCE_VERSION_UNAVAILABLE', 'Не удалось определить версию текущего checkout') from error
    else:
        resource = files('mission_planner').joinpath('data/build-source.json')
        value = (json.loads(resource.read_text()) if resource.is_file() else
                 {'schema': 'aps-build-source-1.0', 'origin': 'unversioned', 'git_commit': None, 'git_dirty': None})
    if not isinstance(value, dict):
        raise PlannerError('SOURCE_VERSION_INVALID', 'Паспорт происхождения сборки должен быть объектом')
    commit, origin = value.get('git_commit'), value.get('origin')
    if (value.get('schema') != 'aps-build-source-1.0' or origin not in ('checkout', 'build_argument', 'source_archive', 'unversioned')
            or (origin == 'unversioned' and commit is not None)
            or (origin != 'unversioned' and (not isinstance(commit, str) or not re.fullmatch(r'(?:[0-9a-f]{40}|[0-9a-f]{64})', commit)))
            or value.get('git_dirty') is not None and type(value['git_dirty']) is not bool):
        raise PlannerError('SOURCE_VERSION_INVALID', 'Паспорт происхождения сборки повреждён')
    return value
