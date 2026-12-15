"""Конструктор, GDS, модель антенн, номинальный L4, три запуска и сохранение.

Научное содержание заменено обозначенной заглушкой. ARIADNA не вызывается,
задержки и чувствительность не вычисляются. --output задаёт новую папку опыта.
"""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from planner import MissionPlanner
from planner.domain import Goals
from planner.plugins.science_channels import read_channel_result
from planner.plugins.experiment.composition import analysis_workflow, compose_experiment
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


def run_example(directory):
    """Создать один физический вход и три программы через обычные операции MSB."""
    root = Path(directory)
    store = ProjectStore(root / "data")
    project = store.create("science-workflow")
    source = build_antenna_input(scan_count=1)
    source.name = "antenna-conditions"
    source.goals = Goals(name="empty-program")
    project.add_item(source)
    planner = MissionPlanner(project, artifact_store=store, run_directory=root / "run")
    description = planner.run_task(source, task="inspect_system_input")
    stations = [row for row in description["objects"] if row["stateful"]]
    target = source.scenario.config["sources"][0]["source_id"]
    components = [
        {"id": row["id"], "title": row["title"], "kind": "antenna", "roles": row["roles"]} for row in stations
    ]
    components.append(
        {"id": "target", "title": "Учебный источник", "kind": "sky_source", "roles": ["target"]}
    )
    bindings = [
        {"component_id": row["id"], "input_ref": source.name, "object_id": row["id"]} for row in stations
    ]
    bindings.append({"component_id": "target", "input_ref": source.name, "object_id": "source:" + target})
    channels = [
        {"channel_id": "nominal-delay", "observation": "ariadna_nominal", "science": "workflow_science"}
    ]
    workflow = analysis_workflow("nominal-processing", channels)
    project.add_item(workflow)
    summaries = []
    for seed in (7, 8, 7):
        name = f"program-{seed}"
        if name not in {item.name for item in project.get_items()}:
            system = compose_experiment(
                name,
                system_id="workflow-example",
                epoch_utc=source.scenario.epoch_utc,
                horizon_s=source.scenario.horizon_s,
                components=components,
                model_bindings=bindings,
                workflow_ref=workflow.name,
                observations=[
                    {
                        "id": "observe",
                        "target_id": "target",
                        "instrument_ids": [row["id"] for row in stations],
                        "duration_s": 20.0,
                    }
                ],
                objectives=[
                    {
                        "name": "exposure",
                        "source": "planning",
                        "metric": "scheduled_time_s",
                        "direction": "max",
                        "unit": "s",
                    }
                ],
                seed=seed,
            )
            project.add_item(system)
        else:
            system = project.get_item(name)
        result = planner.run_task(system, task="evaluate_experiment_system")
        output = project.get_item(result.provenance["system_workflow"]["outputs"]["analysis"]["name"])
        report = read_channel_result(planner.materialize(output))
        assert report["workflow_status"] == "COMPLETE"
        assert report["channels"][0]["status"] == "NOT_AVAILABLE"
        assert report["channels"][0]["metrics"] == {"processed_records": 1}
        summaries.append(
            {
                "seed": seed,
                "result": output.name,
                "workflow_status": report["workflow_status"],
                "science_status": report["status"],
                "processed_records": report["channels"][0]["metrics"]["processed_records"],
            }
        )
    store.save(project.name, project)
    reopened = MissionPlanner(store.open(project.name), artifact_store=store)
    for row in summaries:
        saved = reopened.materialize(reopened.project.get_item(row["result"]))
        assert read_channel_result(saved)["workflow_status"] == "COMPLETE"
    (root / "summary.json").write_text(json.dumps(summaries, ensure_ascii=False, indent=2) + "\n")
    return summaries


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.output is not None:
        print(json.dumps(run_example(args.output), ensure_ascii=False))
    else:
        with TemporaryDirectory(prefix="science-workflow-") as directory:
            print(json.dumps(run_example(directory), ensure_ascii=False))
