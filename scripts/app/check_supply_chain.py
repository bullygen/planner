"""Inventory the local delivery from installed Python metadata, npm locks and actual archives."""

import argparse
import hashlib
from importlib import metadata
import json
from pathlib import Path
import subprocess
import sys
from zipfile import ZipFile

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from scripts.checks.build import checksum as fingerprint
from scripts.planner.dependencies import verify_model_wheel


def python_packages(roots):
    pending = [Requirement(name) for name in roots]
    seen = set()
    components = {}
    while pending:
        requirement = pending.pop()
        dist = metadata.distribution(requirement.name)
        name = canonicalize_name(dist.metadata["Name"])
        if not requirement.specifier.contains(dist.version, prereleases=True):
            raise ValueError(f"2476_CHECK_DEPENDENCY_VERSION: {requirement} conflicts with installed {name} {dist.version}")
        extras = frozenset(requirement.extras)
        if (name, extras) in seen:
            continue
        seen.add((name, extras))
        declared = dist.metadata.get("License-Expression") or dist.metadata.get("License")
        if declared and len(declared) > 160:
            declared = declared.splitlines()[0]
        licenses = [
            str(file)
            for file in dist.files or ()
            if ".dist-info/" in str(file) and file.name.lower().startswith(("license", "copying", "notice"))
        ]
        record = next(file for file in dist.files or () if str(file).endswith(".dist-info/RECORD"))
        components[name] = {
            "name": name,
            "version": dist.version,
            "record_sha256": fingerprint(dist.locate_file(record)),
            "license": declared,
            "license_classifiers": [
                c for c in dist.metadata.get_all("Classifier", []) if c.startswith("License ::")
            ],
            "license_files": {file: fingerprint(dist.locate_file(file)) for file in licenses},
        }
        for raw in dist.requires or []:
            child = Requirement(raw)
            if child.marker is None or any(
                child.marker.evaluate({"extra": extra}) for extra in {"", *extras}
            ):
                pending.append(child)
    return sorted(components.values(), key=lambda row: row["name"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--delivery", type=Path, default=ROOT / "build")
    parser.add_argument(
        "--models-python", type=Path, help="Include the installed optional CPU model environment"
    )
    args = parser.parse_args()
    wheels = sorted((args.delivery / "wheels").glob("*.whl"))
    for wheel in wheels:
        name = canonicalize_name(wheel.name.split("-", 1)[0])
        if name in {"asc-soap-adapter", "asc-gds"}:
            verify_model_wheel(wheel, name)
    (app,) = [p for p in wheels if p.name.startswith("aps_app-")]
    (core,) = [p for p in wheels if p.name.startswith("asc_mission_planner-")]
    with ZipFile(app) as archive:
        inventory = "aps_app/web_assets/dependencies.json"
        notices = [
            inventory,
            "aps_app/web_assets/THIRD_PARTY_NOTICES.txt",
            *[name for name in archive.namelist() if "/third_party/" in name],
        ]
        shipped = json.loads(archive.read(inventory))["packages"]
        numpy = json.loads((ROOT / "src/app/web/toolchain.json").read_bytes())["numpy"]
        if hashlib.sha256(archive.read("aps_app/web_assets/numpy.whl")).hexdigest() != numpy["sha256"]:
            raise ValueError("2489_CHECK_NUMPY_WHEEL: NumPy checksum differs from toolchain.json")
        if not any(item["name"] == "numpy" for item in shipped) or not archive.read(notices[1]):
            raise ValueError("2656_CHECK_WEB_NOTICES: Check the web inventory and third-party notices")
        receipts = {name: hashlib.sha256(archive.read(name)).hexdigest() for name in notices}
    lock = json.loads((ROOT / "src/app/web/package-lock.json").read_bytes())
    web = []
    checksums = {(v.get("integrity"), v.get("version")) for v in lock["packages"].values()}
    for item in shipped:
        allowed = {("sha256-" + numpy["sha256"], numpy["version"])} if item["name"] == "numpy" else checksums
        if not item["integrity"] or (item["integrity"], item["version"]) not in allowed:
            raise ValueError(f'2655_CHECK_WEB_LOCK: Check integrity and version of {item["name"]}')
        if not item["development"]:
            web.append(
                {key: item[key] for key in ("name", "version", "license", "selected_license", "integrity")}
            )
    (extension,) = (args.delivery / "extensions").glob("*.vsix")
    manifest = json.loads((ROOT / "src/app/ide_extension/package.json").read_bytes())
    with ZipFile(extension) as archive:
        packaged = json.loads(archive.read("extension/package.json"))
        if manifest != packaged or not archive.read("extension/LICENSE.txt"):
            raise ValueError("2653_CHECK_VSIX_CONTENT: Check package.json and LICENSE.txt")
        if packaged.get("extensionDependencies") or packaged.get("extensionPack") or any("/node_modules/" in path for path in archive.namelist()):
            raise ValueError("2654_CHECK_VSIX_DEPENDENCIES: Unexpected dependencies in extension")
    for file in (app, core):
        with ZipFile(file) as archive:
            (desc,) = [name for name in archive.namelist() if name.endswith(".dist-info/METADATA")]
            dist = metadata.distribution("aps-app" if file == app else "asc-mission-planner")
            if dist.read_text("METADATA") != archive.read(desc).decode():
                raise ValueError(f"2465_BUILD_WHEEL_IDENTITY: Installed METADATA does not match {file.name}")
    archives = [
        *wheels,
        extension,
        *sorted((args.delivery / "wheels/decision-transformer-deps").glob("*.whl")),
    ]
    report = {
        "format": "aps-local-sbom-1",
        "python": python_packages(["aps-app", "asc-mission-planner"]),
        "web": web,
        "packaged_notices": receipts,
        "artifacts": {str(p.relative_to(args.delivery)): fingerprint(p) for p in archives},

        "ide_extensions": [{key: packaged[key] for key in ("publisher", "name", "version", "license")}],
    }
    if args.models_python:
        roots = [
            "asc-mission-planner[models,training]",
            "asc-ariadna-runtime",
            "asc-aps-decision-transformer",
        ]
        probe = (
            "import json,runpy,sys; fn=runpy.run_path(sys.argv[1])['python_packages']; "
            "print(json.dumps(fn(sys.argv[2:])))"
        )
        report["models"] = json.loads(
            subprocess.check_output([args.models_python, "-I", "-c", probe, Path(__file__).resolve(), *roots])
        )
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(
        json.dumps(
            {
                "python": len(report["python"]),
                "web": len(web),
                "archives": len(report["artifacts"]),
                "models": len(report.get("models", [])),
                "ide_extensions": report["ide_extensions"],
                "inventory_sha256": fingerprint(args.output),
            }
        )
    )


if __name__ == "__main__":
    main()
