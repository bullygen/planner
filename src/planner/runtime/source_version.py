"""Общее происхождение установленного приложения; без знания сценариев."""

import json
import platform
from importlib import metadata
from importlib.resources import files
from inspect import signature
from pathlib import Path
import re
import subprocess

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

from planner.errors import PlannerError


def source_version():
    """Вернуть Git revision checkout либо зафиксированный паспорт wheel.

    Runtime environment не может подменить build revision. Для editable checkout
    свежий HEAD/dirty читается заново, а hashes исполняемых модулей записывает
    software_manifest независимо от состояния Git.
    """
    root = Path(__file__).resolve().parents[3]
    checkout = (root / '.git').is_file() or (root / '.git/HEAD').is_file()
    if checkout and (root / 'src/planner').resolve() == Path(__file__).resolve().parents[1]:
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
        resource = files('planner').joinpath('build-source.json')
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


def dependency_versions(root='asc-mission-planner'):
    """Installed versions of declared dependencies, including root optional extras.

    Follow local distribution metadata and applicable environment markers only;
    never resolve/download packages. Missing optional/required distributions stay
    explicit nulls. Unrelated packages in the environment do not enter the hash.
    """
    package = Requirement(root)
    package.extras.update(metadata.metadata(root).get_all('Provides-Extra') or [])
    versions = requirement_versions([package])
    if 'msb-arch' in versions:  # Preserve the public v3 key.
        versions['msb_arch'] = versions.pop('msb-arch')
    return dict(sorted(versions.items()))


def requirement_versions(requirements):
    """Read installed versions for selected Requirement objects. Apply markers to their dependencies."""
    pending = list(requirements)
    visited, versions = set(), {}
    while pending:
        package = pending.pop()
        name = canonicalize_name(package.name)
        identity = name, frozenset(package.extras)
        if identity in visited:
            continue
        visited.add(identity)
        try:
            versions[name] = metadata.version(name)
            children = metadata.requires(name) or []
        except metadata.PackageNotFoundError:
            versions[name] = None
            continue
        for child in map(Requirement, children):
            if child.marker is None or any(child.marker.evaluate({'extra': extra})
                                           for extra in ('', *sorted(package.extras))):
                pending.append(child)
    return dict(sorted(versions.items()))


def registry_manifest(active, *, data_root=None, planner=None, include_project_inputs=True):
    """Describe the supplied registry without discovering or owning another one."""
    from planner.domain.content import digest
    from planner.runtime.engines.implementation import content_hash, implementation_manifest

    root = Path(__file__).resolve().parents[1]
    sources = {str(path.relative_to(root)): content_hash(path) for path in sorted(root.rglob("*"))
               if path.is_file() and path.suffix in (".py", ".cpp", ".so")}
    versions = dependency_versions()
    checkout_lock = Path(__file__).resolve().parents[3] / "external" / "dependency_manifests" / "sources.lock.json"
    source_lock = (json.loads(checkout_lock.read_text()) if checkout_lock.is_file()
                   else json.loads(files("planner").joinpath("sources.lock.json").read_text()))
    inputs = {}
    plugins = active.application_plugins()
    for plugin in plugins:
        callback = plugin.provenance_inputs
        if callback is not None:
            parameters = signature(callback).parameters
            options = {'context': getattr(active, 'context', None)} if 'context' in parameters else {}
            if not include_project_inputs and 'include_project_inputs' in parameters:
                options['include_project_inputs'] = False
            inputs[plugin.name] = callback(data_root=data_root, **options)
    providers = {plugin.name: {'version': plugin.version, 'requires_core': plugin.requires_core,
        'tasks': {task.TASK: implementation_manifest(task) for task in plugin.tasks},
        'operations': {descriptor.id: implementation_manifest(implementation)
                       for implementation, descriptor in plugin.operations}}
        for plugin in plugins}
    engines = active.provenance() if include_project_inputs else active.provenance(include_project_inputs=False)
    return {"schema": "software-manifest-3.0", **({} if include_project_inputs else {'input_scope':'runtime'}),
            "python": platform.python_version(),
            "application_source": source_version(),
            "packages": versions, "source_sha256": digest(sources),
            "source_lock": source_lock, "source_lock_sha256": digest(source_lock),
            "plugin_inputs": inputs,
            "providers": providers,
            "engines": engines,
            "routine_compilers": planner.routines.provenance() if planner is not None else None}
