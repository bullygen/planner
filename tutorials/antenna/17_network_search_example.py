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
from planner.presets.antenna import build_antenna_input


def inputs():
    """Вернуть (ExperimentIntent, variables): участие станций против пути осей."""
    intent = build_antenna_input(scan_count=1)
    station = deepcopy(intent.snapshot.config['stations'][0])
    station.update(station_id='synthetic-3', name='Учебная станция 4',
        ecef_m=erfa.gd2gc(1, math.radians(10), math.radians(50), 100).tolist())
    intent.snapshot.config['stations'].append(station)
    stations = [row['station_id'] for row in intent.snapshot.config['stations']]
    goal = intent.goals.get_items()[0]
    variables = [
        {'kind': 'source_choice', 'goal_id': goal.name, 'type': 'int', 'bounds': [0, 1],
         'choices': [row['source_id'] for row in intent.snapshot.config['sources'][:2]]},
        {'kind': 'station_subset_choice', 'goal_id': goal.name, 'type': 'int', 'bounds': [0, 1],
         'choices': [stations[:3], stations]},
    ]
    intent.snapshot.config['objectives'] = [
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
