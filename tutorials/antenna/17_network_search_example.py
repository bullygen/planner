"""Выбор источника и состава учебной сети без научного генератора данных.

inputs возвращает задачу и две дискретные переменные L1. Четвёртая станция
имеет явно заданные синтетические координаты; характеристики приводов взяты
из учебного шаблона. CLI сохраняет только intent.json и search.json.
"""
from copy import deepcopy
import argparse
import json
import math
from pathlib import Path

import erfa


from mission_planner.domain import (
    EngineProfile,
    ExperimentIntent,
    Goals,
    ObservationGoal,
    ScenarioSnapshot,
    TimeWindow,
)
from mission_planner.physics.astrometry.geometry import times

def build_antenna_input(*, seed=42, scan_count=8):
    """Явные физические входы этого опыта и окна сканов."""
    epoch = "2026-10-09T00:00:00Z"
    instant = times(epoch, 0., 0.)
    meridian = float(erfa.era00(instant.ut1.jd1, instant.ut1.jd2))
    stations = []
    for index, (longitude, latitude) in enumerate(((-20, 40), (0, 55), (30, 45))):
        stations.append({
            "station_id": f"synthetic-{index}", "name": f"Учебная станция {index + 1}",
            "available": True,
            "ecef_m": erfa.gd2gc(1, math.radians(longitude), math.radians(latitude), 100.).tolist(),
            "initial_state": {"az_deg": 180., "el_deg": 45.},
            "az_limits_deg": [-180., 540.], "el_limits_deg": [5., 90.], "min_elevation_deg": 10.,
            "max_az_speed_deg_s": 10., "max_el_speed_deg_s": 10.,
            "az_acceleration_deg_s2": 5., "el_acceleration_deg_s2": 5., "settle_s": 2.,
            "provenance": {"kind": "synthetic", "flight_validated": False},
        })
    sources = [{"source_id": f"source-{i}", "ra_rad": (meridian + offset) % (2 * math.pi),
                "dec_rad": math.radians(declination), "frame": "ICRF", "enabled": True,
                "provenance": {"kind": "synthetic"}}
               for i, (offset, declination) in enumerate(((-.65, 10), (.6, 15), (-.25, 70), (.4, -5)))]
    horizon = float(scan_count * 120 + 60)
    config = {
        "description": "Учебная геометрия и ограничения движения; не каталог физических станций",
        "sources": sources, "stations": stations, "eop": {"xp_rad": 0., "yp_rad": 0., "dut1_s": 0.},
        "minimum_stations_per_science_scan": 3, "scan_duration_range_s": [20., 30.],
        "geometry_step_s": 5., "constraints": [], "target_observations_per_day": 1400,
        "observation_unit": "network_scan", "data_latency": {"status": "not_modeled"},
        "gds": {"iterations": 300, "restarts": 2, "repair_steps": 80, "seed": seed},
        "planning_metrics": {"action_kinds": ["science_scan"]},
        "objectives": [
            {"name": "scheduled_time", "source": "planning", "metric": "scheduled_time_s", "direction": "max", "unit": "s"},
            {"name": "station_time", "source": "planning", "metric": "resource_time_s", "direction": "min", "unit": "s"},
            {"name": "targets", "source": "planning", "metric": "target_count", "direction": "max", "unit": "1"},
        ],
    }
    scenario = ScenarioSnapshot(frame="ICRF", name="antenna-demo", scenario="antennaarray", epoch_utc=epoch,
                                horizon_s=horizon, time_quantum_s=5., seed=seed, config=config,
                                profile=EngineProfile(twin="antenna", name="scheduling"), sandbox=True)
    goals = Goals(name="goals")
    for index in range(scan_count):
        goals.add(ObservationGoal(name=f"scan-{index}", target_id=sources[index % len(sources)]["source_id"],
                                  kind="science_scan", duration_s=25., resources=[s["station_id"] for s in stations],
                                  windows=[TimeWindow(name="window", start_s=60. + index * 120,
                                                      end_s=100. + index * 120)]))
    return ExperimentIntent(name="antenna-demo", scenario=scenario, goals=goals, seed=seed)


def inputs():
    """Вернуть (ExperimentIntent, variables): участие станций против пути осей."""
    intent = build_antenna_input(scan_count=1)
    station = deepcopy(intent.scenario.config['stations'][0])
    station.update(station_id='synthetic-3', name='Учебная станция 4',
        ecef_m=erfa.gd2gc(1, math.radians(10), math.radians(50), 100).tolist())
    intent.scenario.config['stations'].append(station)
    stations = [row['station_id'] for row in intent.scenario.config['stations']]
    goal = intent.goals.get_items()[0]
    variables = [
        {'kind': 'source_choice', 'goal_id': goal.name, 'type': 'int', 'bounds': [0, 1],
         'choices': [row['source_id'] for row in intent.scenario.config['sources'][:2]]},
        {'kind': 'station_subset_choice', 'goal_id': goal.name, 'type': 'int', 'bounds': [0, 1],
         'choices': [stations[:3], stations]},
    ]
    intent.scenario.config['objectives'] = [
        {'name': 'station_exposure', 'source': 'planning', 'metric': 'resource_time_s',
         'direction': 'max', 'unit': 's'},
        {'name': 'axis_path', 'source': 'execution', 'metric': 'total_slew_path_deg',
         'direction': 'min', 'unit': 'deg'},
    ]
    intent.provenance.update(purpose='explicit_network_search_example', scientific_metrics=False)
    return intent, variables


def main():
    """Сохранить входы малого поиска, не вызывая планировщик и L3."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    intent, variables = inputs()
    args.output.mkdir(parents=True, exist_ok=True)
    for name, data in [('intent.json', intent.to_dict()),
                       ('search.json', {'variables': variables, 'population': 4, 'generations': 1, 'mode': 'pareto'})]:
        (args.output / name).write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n')
    print(args.output)


if __name__ == '__main__':
    main()
