"""Версии и внешние входы штатных моделей L1–L4; ядро не перечисляет приборы."""

from importlib import metadata
from planner.runtime.engines.implementation import content_hash


def evaluation_inputs(intent):
    """ARIADNA input contents invalidate L1 cache; scheduling-only needs no files."""
    profile = intent.snapshot.profile
    if not (profile.observation or profile.science):
        return {}
    settings = intent.snapshot.config.get('science', {}).get('delay_model')
    if not isinstance(settings, dict) or settings.get('engine') != 'ariadna':
        return {}
    from planner.plugins.science.astrometry.ariadna import file_identity
    from planner.plugins.science.astrometry.ariadna_inputs import input_paths, references
    if 'file_refs' in settings:
        return {'delay_model': {key: {'sha256': ref.sha256, 'size_bytes': ref.size_bytes} for key, ref in references(settings).items()}}
    paths = input_paths(settings)
    return {'delay_model': {key: file_identity(path) for key, path in paths.items()}}


def provenance_inputs(*, data_root=None, context=None, include_project_inputs=True, missing=()):
    """Только метаданные/потоковые hashes; без импорта Torch или запуска симулятора."""
    from planner.plugins.science.astrometry.ariadna import runtime_manifest
    versions = {}
    for package in ("msb_arch", "numpy", "scipy", "astropy", "astropy-healpix", "astropy-iers-data", "pyerfa",
                    "scikit-image", "pymoo", "asc-gds", "psutil", "jsonschema", "referencing",
                    "jsonschema-specifications", "rpds-py", "attrs", "torch"):
        try:
            versions[package] = metadata.version(package)
        except metadata.PackageNotFoundError:
            versions[package] = None
    gds_binaries = {}
    if versions['asc-gds'] and 'gds' not in missing:
        distribution = metadata.distribution("asc-gds")
        gds_binaries = {str(path): content_hash(distribution.locate_file(path))
                        for path in distribution.files or [] if str(path).endswith(".so")}
    active = None if 'soap_adapter' in missing else _soap_inputs(data_root, context, include_project_inputs)
    return {"packages": versions, "gds_binary_sha256": gds_binaries,
            "ariadna": runtime_manifest(),
            "soap_active": active}


def _soap_inputs(data_root, context, include_project_inputs):
    from soap_adapter.provenance import soap_installation_root, soap_manifest
    from planner.storage.layout import default_root
    from planner.plugins.twin.spacecraft.soap_storage import catalogue_root
    active = soap_manifest(soap_installation_root(data_root), data_root=catalogue_root(data_root or default_root()))
    if active is not None and not include_project_inputs:
        active.pop('actual_assets_sha256',None)
    elif active is not None and context is not None:
        from planner.plugins.twin.spacecraft.soap_storage import recorded_inputs
        refs = context.model_inputs.get('soap')
        if refs is None:
            refs = recorded_inputs(context.artifact_store, context.project_id)
        if refs is not None:
            active['actual_assets_sha256'] = {name: raw['sha256'] for name, raw in refs.items()}
    return active
