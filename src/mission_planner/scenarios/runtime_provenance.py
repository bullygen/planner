"""Версии и внешние входы штатных моделей L1–L4; ядро не перечисляет приборы."""

from importlib import metadata
from mission_planner.app.provenance import content_hash
from mission_planner.plugins.twin.soap_adapter.provenance import soap_installation_root, soap_manifest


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
    from mission_planner.plugins.science.ariadna import runtime_manifest
    return {"packages": versions, "gds_binary_sha256": gds_binaries,
            "ariadna": runtime_manifest(),
            "soap_active": soap_manifest(soap_installation_root(data_root))}
