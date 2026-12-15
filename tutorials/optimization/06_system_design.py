"""Выбор параметров общего опыта с повторной подготовкой и реальными L2/L3.

Учебная сеть антенн: длительность наблюдения и время успокоения привода.
Научная генерация выключена; показатели описывают расписание, не качество РСДБ.
"""

import argparse
import json
from pathlib import Path

from planner import MissionPlanner
from planner.domain import Goals, MissionProject
from planner.plugins.experiment.system_search_tasks import design_candidate
from planner.plugins.experiment.composition import compose_experiment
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


def make_experiment(directory):
    """Подготовить исходную сеть и общую программу без запуска вычислений."""
    physical = build_antenna_input(scan_count=1)
    physical.name = "network-input"
    physical.goals = Goals(name="physical-input")
    components = [{"id": "target", "title": "Учебный источник", "kind": "sky_source", "roles": ["target"]}]
    bindings = [{"component_id": "target", "input_ref": physical.name, "object_id": "source:source-0"}]
    participants = []
    for station in physical.scenario.config["stations"]:
        identity = station["station_id"]
        participants.append(identity)
        components.append(
            {"id": identity, "title": station["name"], "kind": "antenna", "roles": ["carrier", "instrument"]}
        )
        bindings.append(
            {"component_id": identity, "input_ref": physical.name, "object_id": "station:" + identity}
        )
    system = compose_experiment(
        "integration-study",
        system_id="network",
        epoch_utc=physical.scenario.epoch_utc,
        horizon_s=physical.scenario.horizon_s,
        components=components,
        model_bindings=bindings,
        observations=[
            {
                "id": "scan",
                "target_id": "target",
                "instrument_ids": participants,
                "duration_s": 25.0,
            }
        ],
    )
    project = MissionProject(name="system-design-example")
    project.add_item(physical)
    project.add_item(system)
    return MissionPlanner(project, run_directory=Path(directory)), system


def variables():
    """Длительность меняет программу, время успокоения — физический вход."""
    return [
        {
            "name": "integration_s",
            "bounds": [20.0, 30.0],
            "step": 5.0,
            "targets": [{"path": ["observations", 0, "duration_s"]}],
        },
        {
            "name": "settle_s",
            "bounds": [2.0, 4.0],
            "step": 0.5,
            "targets": [
                {"input_ref": "network-input", "path": ["scenario", "config", "stations", 0, "settle_s"]}
            ],
        },
    ]


def run(directory):
    """Найти малую выборку вариантов, восстановить один и повторить его расчёт."""
    planner, system = make_experiment(directory)
    with planner:
        result = planner.run_task(
            system,
            task="optimize_experiment_system",
            variables=variables(),
            parameters={"generations": 1, "population": 4},
            repair_limit=0,
        )
        saved = design_candidate(planner, result)
        selected = planner.run_task(result, task="select_experiment_design", index=0)
        repeated = planner.run_task(selected, task="evaluate_experiment_system", repair_limit=0)
        assert repeated.feasible and repeated.objectives == saved["evaluation"]["objectives"]
        return {
            "evaluations": result.results["evaluation_count"],
            "front_size": len(result.results["front"]),
            "selected_parameters": saved["values"],
            "objectives": repeated.objectives,
            "objective_units": repeated.objective_units,
            "science_enabled": repeated.science is not None,
        }


def main():
    """Сравнить выбранные параметры по сохранённым физическим исполнениям."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, required=True)
    print(json.dumps(run(parser.parse_args().directory), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
