"""Локальный инспектор сохранённой телеметрии antennaarray: поля станций без ресурсов КА.

Выполняет учебный GDS, L3 через MSB и сохраняет JSON-сводку и PNG.
Станции/источники синтетические; flight/science acceptance не подменяется.
"""

import argparse
import json
from pathlib import Path

from planner.runtime.plots import render_plot
from planner.runtime.telemetry import telemetry_summary
from planner import MissionPlanner
from planner.storage.local_project_store import ProjectStore
from planner.presets.antenna import build_antenna_input


def main():
    """Сохранить ленивый проект; повторно открытый inspector материализует его trace."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("build/telemetry-example"))
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    store = ProjectStore(args.output / "data")
    project_id = "antenna-telemetry"
    try:
        project = store.open(project_id)
    except FileNotFoundError:
        project = store.create(project_id)
        project.add_item(build_antenna_input(scan_count=4))
    planner = MissionPlanner(project, artifact_store=store, payload_threshold_bytes=100)
    result = planner.evaluate(project.get_item("antenna-demo"))
    store.save(project_id, project)
    reopened = store.open(project_id)
    result = MissionPlanner(reopened, artifact_store=store).materialize(reopened.get_item(result.name))
    summary = telemetry_summary(result)
    (args.output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2))
    (args.output / "elevation.png").write_bytes(render_plot(result, "resources"))
    (args.output / "azimuth.png").write_bytes(render_plot(result, "resources", field="az_deg"))
    print(json.dumps({"feasible": result.feasible, "fields": len(summary["fields"]),
                      "output": str(args.output)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
