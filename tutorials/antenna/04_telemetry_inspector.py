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
from planner.presets.antenna import network_scan_program


def build_antenna_input(*, seed=42, scan_count=8):
    """Учебная сеть из трёх синтетических станций с одинаковыми приводами."""
    station = {
        "initial_state": {"az_deg": 180., "el_deg": 45.},
        "az_limits_deg": [-180., 540.], "el_limits_deg": [5., 90.],
        "min_elevation_deg": 10.,
        "max_az_speed_deg_s": 10., "max_el_speed_deg_s": 10.,
        "az_acceleration_deg_s2": 5., "el_acceleration_deg_s2": 5.,
        "settle_s": 2.,
    }
    config = {
        "description": "Учебные станции с заданными координатами и пределами движения приводов",
        "eop": {"xp_rad": 0., "yp_rad": 0., "dut1_s": 0.},
        "minimum_stations_per_science_scan": 3,
        "scan_duration_range_s": [20., 30.],
        "geometry_step_s": 5.,
        "constraints": [],
        "target_observations_per_day": 1400,
        "observation_unit": "network_scan",
        "data_latency": {"status": "not_modeled"},
        "gds": {"iterations": 300, "restarts": 2, "repair_steps": 80, "seed": seed},
    }
    # Максимизируем время сканов и охват целей, минимизируем суммарное время станций.
    return network_scan_program(
        seed=seed, scan_count=scan_count, duration_s=25., config=config,
        epoch_utc="2026-10-09T00:00:00Z", horizon_s=float(scan_count * 120 + 60), time_quantum_s=5.,
        station=station, locations_deg=[(-20, 40), (0, 55), (30, 45)], altitude_m=100.,
        offsets_rad_dec_deg=[(-0.65, 10), (0.6, 15), (-0.25, 70), (0.4, -5)],
    )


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
