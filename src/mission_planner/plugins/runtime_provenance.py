"""Версии и внешние входы штатных моделей L1–L4; ядро не перечисляет приборы."""

from importlib import metadata
from mission_planner.app.provenance import content_hash
from soap_adapter.provenance import soap_installation_root, soap_data_root, soap_manifest


def evaluation_inputs(intent):
    """ARIADNA input contents invalidate L1 cache; scheduling-only needs no files."""
    profile = intent.scenario.profile
    if not (profile.observation or profile.science):
        return {}
    settings = intent.scenario.config.get('science', {}).get('delay_model')
    if not isinstance(settings, dict) or settings.get('engine') != 'ariadna':
        return {}
    from pathlib import Path
    from mission_planner.plugins.science.astrometry.ariadna import file_identity
    catalogue = Path(settings['eop_path']).expanduser().resolve().parent
    paths = {'ephemeris': settings['ephemeris_path'], 'eop': settings['eop_path'],
             **{name: catalogue / name for name in ('VLBI_ocload_40.cat', 'VLBI_atmload4_12.cat', 'antenna-info.cat')}}
    return {'delay_model': {key: file_identity(path) for key, path in paths.items()}}


def provenance_inputs(*, data_root=None):
    """Только метаданные/потоковые hashes; без импорта Torch или запуска симулятора."""
    versions = {package: metadata.version(package) for package in
                ("msb_arch", "numpy", "scipy", "astropy", "astropy-healpix", "astropy-iers-data", "pyerfa",
                 "scikit-image", "pymoo", "asc-gds", "psutil", "jsonschema", "referencing",
                 "jsonschema-specifications", "rpds-py", "attrs")}
    try:
        versions["torch"] = metadata.version("torch")
    except metadata.PackageNotFoundError:
        versions["torch"] = None
    distribution = metadata.distribution("asc-gds")
    gds_binaries = {str(path): content_hash(distribution.locate_file(path)) for path in distribution.files or [] if str(path).endswith(".so")}
    from mission_planner.plugins.science.astrometry.ariadna import runtime_manifest
    return {"packages": versions, "gds_binary_sha256": gds_binaries,
            "ariadna": runtime_manifest(),
            "soap_active": soap_manifest(soap_installation_root(data_root), data_root=soap_data_root(data_root))}
