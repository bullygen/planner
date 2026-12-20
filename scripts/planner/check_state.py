"""Capture/read a persistent pre-migration MSB project without scientific models.

The separate verification mode opens a saved copy and replays its journal in a
fresh object graph. No original project, artifact or journal is rewritten.
"""

import argparse
import importlib
import json
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("capture", "verify"))
    parser.add_argument("--directory", required=True, type=Path)
    parser.add_argument("--package", choices=("mission_planner", "planner"), required=True)
    args = parser.parse_args()
    domain = importlib.import_module(args.package + ".domain")
    runtime = ".app" if args.package == "mission_planner" else ".runtime"
    MissionPlanner = importlib.import_module(args.package + runtime + ".manipulator").MissionPlanner
    ProjectStore = importlib.import_module(args.package + ".storage.local_project_store").ProjectStore
    directory = args.directory.resolve()
    receipt = directory / "receipt.json"
    if args.mode == "capture":
        if directory.exists():
            raise SystemExit(f"2496_CHECK_RECEIPT_OCCUPIED: Refusing to replace {directory}")
        directory.mkdir(parents=True)
        store = ProjectStore(directory / "data")
        project = store.create("baseline", title="Migration baseline")
        source = project.to_dict()
        planner = MissionPlanner(project, plugins=(), journal_path=directory / "journal.json")
        scene = domain.ModelSnapshot(name="declared-input", snapshot="laboratory", frame="ICRF",
            epoch_utc="2026-11-18T00:00:00Z", horizon_s=60., time_quantum_s=1.,
            profile=domain.EngineProfile(name="no-numerical-provider"))
        planner.configure(project, entity=scene.to_dict())
        store.save(project.name, project)
        reference = store.put_artifact(project.name, b"time_s,flux_jy\n0,1.2\n1,1.3\n",
                                       role="measurements", media_type="text/csv")
        bundle = store.export_bundle(project.name, directory / "baseline.tar.gz")
        saved = {"source": source, "expected": project.to_dict(), "fingerprint": project.fingerprint(),
                 "artifact": reference.to_dict(), "bundle": bundle.name,
                 "physical_science": False, "units": {"time": "s", "flux": "Jy"}}
        receipt.write_text(json.dumps(saved, indent=2, ensure_ascii=False) + "\n")
        planner.close()
    saved = json.loads(receipt.read_text())
    store = ProjectStore(directory / "data")
    original = store.open("baseline")
    assert original.to_dict() == saved["expected"]
    assert original.fingerprint() == saved["fingerprint"]
    reference = domain.ArtifactRef.from_dict(saved["artifact"])
    assert store.read_artifact("baseline", reference) == b"time_s,flux_jy\n0,1.2\n1,1.3\n"
    fresh = domain.MissionProject.from_dict(saved["source"])
    planner = MissionPlanner(fresh, plugins=())
    replay = planner.replay(json.loads((directory / "journal.json").read_text()))
    assert not replay.failed, replay.failed
    assert fresh.to_dict() == saved["expected"]
    assert store.open("baseline").to_dict() == saved["expected"]
    planner.close()
    print(json.dumps({"status": "PASS", "mode": args.mode, "package": args.package,
                      "fingerprint": saved["fingerprint"], "physical_science": False}))


if __name__ == "__main__":
    main()
