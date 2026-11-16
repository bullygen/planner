"""Локальный ICRF3 → выбранный источник → собственный список сканов через MSB.

Передайте текстовый каталог ICRF3 S/X и ID источника из него. Входы сети и
запрос скана заданы ниже; готовый проект и JSON с чужим сценарием не нужны.
Пример сохраняет кандидатов. Видимость и движение проверяются отдельно L2/L3.
"""
import argparse
import json
import math
from pathlib import Path
import erfa
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import EngineProfile, ExperimentIntent, Goals, ScenarioSnapshot
from mission_planner.storage.local_project_store import ProjectStore


def build_input():
    """Три учебные станции: геодезические углы deg, высота m, скорости deg/s."""
    stations = []
    for index, (longitude, latitude) in enumerate(((-20., 40.), (0., 55.), (30., 45.))):
        stations.append({
            "station_id": f"station-{index}", "available": True,
            "ecef_m": erfa.gd2gc(1, math.radians(longitude), math.radians(latitude), 100.).tolist(),
            "initial_state": {"az_deg": 180., "el_deg": 45.},
            "az_limits_deg": [-180., 540.], "el_limits_deg": [5., 90.],
            "min_elevation_deg": 10., "max_az_speed_deg_s": 10., "max_el_speed_deg_s": 10.,
            "az_acceleration_deg_s2": 5., "el_acceleration_deg_s2": 5., "settle_s": 2.,
            "provenance": {"kind": "synthetic"},
        })
    return ExperimentIntent(name="network", goals=Goals(name="selected-scans"), scenario=ScenarioSnapshot(
        name="network", scenario="antennaarray", frame="ICRF", epoch_utc="2026-10-09T00:00:00Z",
        horizon_s=180., time_quantum_s=5., sandbox=True, profile=EngineProfile(name="network", twin="antenna"),
        config={"stations": stations, "sources": [], "minimum_stations_per_science_scan": 3,
                "scan_duration_range_s": [20., 30.], "constraints": [],
                "eop": {"xp_rad": 0., "yp_rad": 0., "dut1_s": 0.}},
    ))


def main(args):
    store = ProjectStore(args.data_root)
    project = store.create(args.project)
    with store.lock(args.project):
        intent = build_input()
        project.add_item(intent)
        # Научный каталог — явный внешний вход; копия сохраняется с проектом.
        (store.project_path(project.name) / "files" / "icrf3.txt").write_bytes(args.catalogue_file.read_bytes())
        planner = MissionPlanner(project, artifact_store=store)
        catalogue = planner.run_task(intent, file_path="icrf3.txt", task="import_icrf3")
        # 25 s интегрирования; начало можно сдвинуть на ±15 s от t=60 s.
        requests = [{"candidate_id": "chosen-scan", "source_id": args.source_id,
                     "station_ids": [s["station_id"] for s in intent.scenario.config["stations"]],
                     "duration_s": 25., "preferred_start_s": 60., "flexibility_s": 15.}]
        selected = planner.run_task(intent, catalogue_name=catalogue.name, scan_intents=requests,
                                   task="generate_antenna_candidates")
        store.save(project.name, project)
    assert selected.goals.get("chosen-scan").target_id == args.source_id
    print(json.dumps({"catalogue": catalogue.name, "intent": selected.name,
                      "candidate_count": len(selected.goals.get_items())}, ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--project", default="catalogue-example")
    parser.add_argument("--catalogue-file", type=Path, required=True, help="Локальный ICRF3 S/X")
    parser.add_argument("--source-id", required=True, help="ID выбранного источника в ICRF3")
    main(parser.parse_args())
