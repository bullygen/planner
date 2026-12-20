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
                       ('search.json', {'variables': variables, 'parameters': {'population': 4, 'generations': 1}, 'mode': 'pareto'})]:
        (args.output / name).write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n')
    print(args.output)


if __name__ == '__main__':
    main()
