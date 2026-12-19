"""Small, local L1 studies over an executable experiment. No APS installation required."""
import argparse
import csv
import json
from math import isfinite
from pathlib import Path
from runpy import run_path
from statistics import fmean, median, pstdev
from types import SimpleNamespace

from planner.client.project_inputs import run_local_experiment
from planner.domain import TwinRunResult
from planner.errors import PlannerError


def load_experiment(entry):
    """Load the adjacent trusted Python program without running its CLI."""
    return SimpleNamespace(**run_path(str(Path(entry).with_name('main.py'))))


def world_input(project, component=None):
    """Select the single experiment system even after a board edit renames its inputs."""
    world, = (item for item in project.get_items() if getattr(item, 'format_id', None) == 'experiment-system-1.0')
    if component is None:
        return world
    name, = {row['input_ref'] for row in world.data['model_bindings'] if row['component_id'] == component}
    return project.get_item(name)


def observation_results(project, run_experiment):
    """Execute a measurement program and name its four outputs for saving or comparing."""
    from planner import MissionPlanner

    with MissionPlanner(project) as planner:
        results = run_experiment(planner, project)
        keys = ('plan', 'execution', 'measurements', 'estimate')
        return {key: value.to_dict() for key, value in zip(keys, results, strict=True)}


def summarize(rows, *, x, y, directory):
    """Export all observations and describe the response without dropping failed measurements."""
    from matplotlib.figure import Figure

    rows = list(rows)
    if not rows or any(row.get(key) is None or not isfinite(row[key]) for row in rows for key in (x, y)):
        raise ValueError('Для сравнения нужны конечные значения параметра и критерия')
    data = [row[y] for row in rows]
    stats = dict(count=len(data), mean=fmean(data), median=median(data), std=pstdev(data),
                 minimum=min(data), maximum=max(data))
    folder = Path(directory)
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / 'results.csv').open('w', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    figure = Figure(figsize=(9, 4), layout='constrained')
    response, distribution = figure.subplots(1, 2, gridspec_kw={'width_ratios': [2, 1]})
    response.scatter([row[x] for row in rows], data, color='#185692')
    response.axhline(stats['median'], color='#697787', linestyle='--', label='Медиана')
    response.set(xlabel=x, ylabel=y)
    response.legend()
    distribution.hist(data, bins='auto', color='#4578ac', edgecolor='white')
    distribution.set(xlabel=y, ylabel='Число запусков')
    figure.savefig(folder / 'results.png', dpi=150)
    return stats


def sweep(entry, change, score, *, x, y, values, maximize=False):
    """Enumerate a finite design space. Each point starts from a fresh world and keeps its run."""
    parser = argparse.ArgumentParser(description=f'Поиск L1 по {x}, критерий {y}',
                                     epilog='Передайте научные файлы через --soap-files, --ephemeris, --eop и --input.')
    parser.add_argument('--directory', type=Path, default=Path('study'))
    parser.add_argument('--values', type=float, nargs='+', default=values, help='Значения ' + x)
    args, inputs = parser.parse_known_args()
    program = load_experiment(entry)
    rows = []
    for value in args.values:
        if not isfinite(value):
            parser.error('Укажите конечные значения ' + x)
        project = program.make_project()
        change(project, value)
        result = run_local_experiment(project, program.run_experiment, [*inputs, '--data-root', str(args.directory)])
        if isinstance(result, tuple) and len(result) > 1 and isinstance(result[1], TwinRunResult):
            if result[0].status != 'FEASIBLE' or not result[1].success:
                raise PlannerError('EXAMPLE_EXECUTION_FAILED', 'Проверьте план и исполнение', parameter=x, value=value)
        metrics = score(result)
        rows.append({x: value, **(metrics if isinstance(metrics, dict) else {y: metrics})})
    stats = summarize(rows, x=x, y=y, directory=args.directory)
    best = (max if maximize else min)(rows, key=lambda row: row[y])
    print(json.dumps({'best': best, y: stats}, ensure_ascii=False))
    return best
