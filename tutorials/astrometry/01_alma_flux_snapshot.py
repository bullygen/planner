"""Явный запрос ALMA → версия MSB с исходным XML и SHA256; без SOAP и изменения плана."""

import argparse
import json
from pathlib import Path

from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import MissionProject
from mission_planner.plugins.science.data_products import calibration_catalogue
from mission_planner.storage.local_project_store import atomic_json


def main(source_name, date_utc, frequency_hz, output, allow_fallback):
    project = MissionProject(name="alma-example")
    catalogue = calibration_catalogue(name="catalogue-to-refresh")
    project.add_item(catalogue)
    planner = MissionPlanner(project)
    snapshot = planner.run_task(catalogue,
        requests=[{"source_name": source_name, "date_utc": date_utc, "frequency_hz": frequency_hz}],
        allow_fallback=allow_fallback, task='refresh_calibration_flux')
    atomic_json(output, snapshot.to_dict())
    print(json.dumps({"snapshot": snapshot.name, "estimates": snapshot.data["estimates"],
                      "output": str(output), "catalogue_changed": False}, ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True)
    parser.add_argument("--date", required=True, help="YYYY-MM-DD UTC")
    parser.add_argument("--frequency-hz", type=float, required=True)
    parser.add_argument("--output", type=Path, default=Path("build/certification/alma-flux-snapshot.json"))
    parser.add_argument("--allow-fallback", action="store_true")
    args = parser.parse_args()
    main(args.source, args.date, args.frequency_hz, args.output, args.allow_fallback)
