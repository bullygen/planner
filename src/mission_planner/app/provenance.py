"""Внешние зависимости MSB replay: source digest, версии, seeds и входные hashes."""

import json
import platform
from functools import lru_cache
from importlib import metadata
from importlib.resources import files
from pathlib import Path

from mission_planner.errors import PlannerError
from mission_planner.storage.local_project_store import digest, file_digest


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


def software_manifest(*, data_root=None, registry=None, planner=None):
    """Изменение любого локального физического/доменного модуля меняет cache key."""
    if planner is not None:
        data_root = data_root if data_root is not None else getattr(planner.artifact_store, "root", None)
        registry = registry if registry is not None else planner.registry
    root = Path(__file__).resolve().parents[1]
    sources = {str(path.relative_to(root)): content_hash(path) for path in sorted(root.rglob("*"))
               if path.is_file() and path.suffix in (".py", ".cpp", ".so")}
    versions = {package: metadata.version(package) for package in ("msb_arch", "jsonschema", "referencing")}
    checkout_lock = Path(__file__).resolve().parents[3] / "external" / "dependency_manifests" / "sources.lock.json"
    source_lock = (json.loads(checkout_lock.read_text()) if checkout_lock.is_file()
                   else json.loads(files("mission_planner").joinpath("data/sources.lock.json").read_text()))
    if registry is None:
        from mission_planner.app.registry import default_registry
        registry = default_registry()
    inputs = {plugin.name: plugin.provenance_inputs(data_root=data_root)
              for plugin in registry.application_plugins() if plugin.provenance_inputs is not None}
    from mission_planner.app.source_version import source_version
    return {"schema": "software-manifest-3.0", "python": platform.python_version(),
            "application_source": source_version(),
            "packages": versions, "source_sha256": digest(sources),
            "source_lock": source_lock, "source_lock_sha256": digest(source_lock),
            "plugin_inputs": inputs,
            "engines": registry.provenance() if registry is not None else None,
            "routine_compilers": planner.routines.provenance() if planner is not None else None}
