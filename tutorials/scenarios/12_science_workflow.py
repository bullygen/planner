"""Конструктор → GDS → модель антенн → номинальный L4, три запуска и сохранение.

Научное содержание заменено обозначенной заглушкой. ARIADNA не вызывается,
задержки и чувствительность не вычисляются. --output задаёт новую папку опыта.
"""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import Goals
from mission_planner.plugins.science_channels import read_channel_result
from mission_planner.plugins.experiment.composition import analysis_workflow, compose_experiment
from mission_planner.storage.local_project_store import ProjectStore


import math
import erfa
from mission_planner.domain import (
    EngineProfile,
    ExperimentIntent,
    ObservationGoal,
    ScenarioSnapshot,
    TimeWindow,
)
from mission_planner.physics.astrometry.geometry import times


def build_antenna_input(*, seed=42, scan_count=8):
    """Явные физические входы этого опыта и окна сканов."""
    epoch = "2026-10-09T00:00:00Z"
    instant = times(epoch, 0.0, 0.0)
    meridian = float(erfa.era00(instant.ut1.jd1, instant.ut1.jd2))
    stations = []
    for index, (longitude, latitude) in enumerate(((-20, 40), (0, 55), (30, 45))):
        stations.append(
            {
                "station_id": f"synthetic-{index}",
                "name": f"Учебная станция {index + 1}",
                "available": True,
                "ecef_m": erfa.gd2gc(1, math.radians(longitude), math.radians(latitude), 100.0).tolist(),
                "initial_state": {"az_deg": 180.0, "el_deg": 45.0},
                "az_limits_deg": [-180.0, 540.0],
                "el_limits_deg": [5.0, 90.0],
                "min_elevation_deg": 10.0,
                "max_az_speed_deg_s": 10.0,
                "max_el_speed_deg_s": 10.0,
                "az_acceleration_deg_s2": 5.0,
                "el_acceleration_deg_s2": 5.0,
                "settle_s": 2.0,
                "provenance": {"kind": "synthetic", "flight_validated": False},
            }
        )
    sources = [
        {
            "source_id": f"source-{i}",
            "ra_rad": (meridian + offset) % (2 * math.pi),
            "dec_rad": math.radians(declination),
            "frame": "ICRF",
            "enabled": True,
            "provenance": {"kind": "synthetic"},
        }
        for i, (offset, declination) in enumerate(((-0.65, 10), (0.6, 15), (-0.25, 70), (0.4, -5)))
    ]
    horizon = float(scan_count * 120 + 60)
    config = {
        "description": "Учебная геометрия и ограничения движения; не каталог физических станций",
        "sources": sources,
        "stations": stations,
        "eop": {"xp_rad": 0.0, "yp_rad": 0.0, "dut1_s": 0.0},
        "minimum_stations_per_science_scan": 3,
        "scan_duration_range_s": [20.0, 30.0],
        "geometry_step_s": 5.0,
        "constraints": [],
        "target_observations_per_day": 1400,
        "observation_unit": "network_scan",
        "data_latency": {"status": "not_modeled"},
        "gds": {"iterations": 300, "restarts": 2, "repair_steps": 80, "seed": seed},
        "planning_metrics": {"action_kinds": ["science_scan"]},
        "objectives": [
            {
                "name": "scheduled_time",
                "source": "planning",
                "metric": "scheduled_time_s",
                "direction": "max",
                "unit": "s",
            },
            {
                "name": "station_time",
                "source": "planning",
                "metric": "resource_time_s",
                "direction": "min",
                "unit": "s",
            },
            {
                "name": "targets",
                "source": "planning",
                "metric": "target_count",
                "direction": "max",
                "unit": "1",
            },
        ],
    }
    scenario = ScenarioSnapshot(
        frame="ICRF",
        name="antenna-demo",
        scenario="antennaarray",
        epoch_utc=epoch,
        horizon_s=horizon,
        time_quantum_s=5.0,
        seed=seed,
        config=config,
        profile=EngineProfile(twin="antenna", name="scheduling"),
        sandbox=True,
    )
    goals = Goals(name="goals")
    for index in range(scan_count):
        goals.add(
            ObservationGoal(
                name=f"scan-{index}",
                target_id=sources[index % len(sources)]["source_id"],
                kind="science_scan",
                duration_s=25.0,
                resources=[s["station_id"] for s in stations],
                windows=[TimeWindow(name="window", start_s=60.0 + index * 120, end_s=100.0 + index * 120)],
            )
        )
    return ExperimentIntent(name="antenna-demo", scenario=scenario, goals=goals, seed=seed)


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
                        "window_s": [60.0, 90.0],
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
