"""Внешние зависимости MSB replay: source digest, версии, seeds и входные hashes."""

import json
import platform
from functools import lru_cache
from importlib import metadata
from importlib.resources import files
from pathlib import Path

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

from planner.errors import PlannerError
from planner.storage.local_project_store import digest, file_digest


def _stamp(path):
    """ctime обнаруживает перезапись даже при восстановленном mtime."""
    state = path.stat()
    return state.st_dev, state.st_ino, state.st_size, state.st_mtime_ns, state.st_ctime_ns


@lru_cache(maxsize=2048)
def _file_hash(path, stamp):
    """Хранить только digest; большой native/ephemeris файл читается потоком."""
    return file_digest(path)


def content_hash(path):
    """Повторное чтение нужно только после изменения файла; гонка запрещает cache hit."""
    path = Path(path).resolve()
    before = _stamp(path)
    value = _file_hash(path, before)
    if _stamp(path) != before:
        raise PlannerError("PROVENANCE_INPUT_CHANGED", "Файл изменился во время чтения версии", path=str(path))
    return value


def dependency_versions(root='asc-mission-planner'):
    """Installed versions of declared dependencies, including root optional extras.

    Follow local distribution metadata and applicable environment markers only;
    never resolve/download packages. Missing optional/required distributions stay
    explicit nulls. Unrelated packages in the environment do not enter the hash.
    """
    extras = metadata.metadata(root).get_all('Provides-Extra') or []
    pending = [(root, frozenset(extras))]
    visited, versions = set(), {}
    while pending:
        name, requested_extras = pending.pop()
        name = canonicalize_name(name)
        identity = name, requested_extras
        if identity in visited:
            continue
        visited.add(identity)
        key = 'msb_arch' if name == 'msb-arch' else name  # Preserve the public v3 key.
        try:
            versions[key] = metadata.version(name)
            requirements = metadata.requires(name) or []
        except metadata.PackageNotFoundError:
            versions[key] = None
            continue
        for text in requirements:
            requirement = Requirement(text)
            if requirement.marker is None or any(requirement.marker.evaluate({'extra': extra})
                                                  for extra in ('', *sorted(requested_extras))):
                pending.append((requirement.name, frozenset(requirement.extras)))
    return dict(sorted(versions.items()))


def evaluation_input_manifest(intent, *, plugins=None):
    """Content identities supplied by installed domains for this evaluation."""
    from planner.runtime.extensions import installed_plugins, validate_plugins
    selected = installed_plugins() if plugins is None else validate_plugins(plugins)
    return {plugin.name: plugin.evaluation_inputs(intent) for plugin in selected
            if plugin.evaluation_inputs is not None}


def software_manifest(*, data_root=None, registry=None, planner=None, include_project_inputs=True):
    """Изменение любого локального физического/доменного модуля меняет cache key."""
    if planner is not None:
        data_root = data_root if data_root is not None else getattr(planner.artifact_store, "root", None)
        registry = registry if registry is not None else planner.registry
    root = Path(__file__).resolve().parents[1]
    sources = {str(path.relative_to(root)): content_hash(path) for path in sorted(root.rglob("*"))
               if path.is_file() and path.suffix in (".py", ".cpp", ".so")}
    versions = dependency_versions()
    checkout_lock = Path(__file__).resolve().parents[3] / "external" / "dependency_manifests" / "sources.lock.json"
    source_lock = (json.loads(checkout_lock.read_text()) if checkout_lock.is_file()
                   else json.loads(files("planner").joinpath("data/sources.lock.json").read_text()))
    if registry is None:
        from planner.runtime.registry import default_registry
        registry = default_registry()
    from inspect import signature
    inputs = {}
    for plugin in registry.application_plugins():
        callback = plugin.provenance_inputs
        if callback is not None:
            parameters = signature(callback).parameters
            options = {'context': getattr(registry, 'context', None)} if 'context' in parameters else {}
            if not include_project_inputs and 'include_project_inputs' in parameters:
                options['include_project_inputs'] = False
            inputs[plugin.name] = callback(data_root=data_root, **options)
    from planner.runtime.registry import implementation_manifest
    providers = {plugin.name: {'version': plugin.version, 'requires_core': plugin.requires_core,
        'tasks': {task.TASK: implementation_manifest(task) for task in plugin.tasks},
        'operations': {descriptor.id: implementation_manifest(implementation)
                       for implementation, descriptor in plugin.operations}}
        for plugin in registry.application_plugins()}
    from planner.runtime.source_version import source_version
    return {"schema": "software-manifest-3.0", **({} if include_project_inputs else {'input_scope':'runtime'}),
            "python": platform.python_version(),
            "application_source": source_version(),
            "packages": versions, "source_sha256": digest(sources),
            "source_lock": source_lock, "source_lock_sha256": digest(source_lock),
            "plugin_inputs": inputs,
            "providers": providers,
            "engines": registry.provenance() if include_project_inputs else registry.provenance(include_project_inputs=False),
            "routine_compilers": planner.routines.provenance() if planner is not None else None}
