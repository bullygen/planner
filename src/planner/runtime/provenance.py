"""Сведения о расчёте для воспроизведения в MSB."""

from importlib import metadata as metadata

from planner.runtime.engines.implementation import content_hash as content_hash
from planner.runtime.extensions import evaluation_input_manifest as evaluation_input_manifest
from planner.runtime.source_version import (
    dependency_versions as dependency_versions,
    registry_manifest,
    requirement_versions as requirement_versions,
)


def software_manifest(*, data_root=None, registry=None, planner=None, include_project_inputs=True):
    """Изменение любого локального физического/доменного модуля меняет cache key."""
    if planner is not None:
        data_root = data_root if data_root is not None else getattr(planner.artifact_store, "root", None)
        registry = registry if registry is not None else planner.registry
    from planner.runtime.registry import registry_scope
    with registry_scope(registry) as active:
        return registry_manifest(active, data_root=data_root, planner=planner,
                                 include_project_inputs=include_project_inputs)
