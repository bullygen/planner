"""Small, local L1 studies over an executable experiment. No APS installation required."""
import csv
import json
import os
from math import isfinite
from pathlib import Path
from statistics import fmean, median, pstdev

from planner.errors import PlannerError


def world_input(project, component=None):
    """Select the single experiment system even after a board edit renames its inputs."""
    worlds = [item for item in project.get_items() if getattr(item, 'format_id', None) == 'experiment-system-1.0']
    if len(worlds) != 1:
        raise PlannerError('STUDY_WORLD_CARDINALITY', 'Выберите проект с одним миром эксперимента', count=len(worlds))
    world = worlds[0]
    if component is None:
        return world
    names = {row['input_ref'] for row in world.data['model_bindings'] if row['component_id'] == component}
    if len(names) != 1:
        raise PlannerError('STUDY_COMPONENT_BINDING_CARDINALITY', 'Для компонента нужен один вход',
                           component=component, count=len(names))
    return project.get_item(names.pop())


def analyze(plan, execution, directory, *, world=None, models=()):
    """Export the checked commands, their L3 receipts and GDS evidence when recorded."""
    from planner.runtime.telemetry.observations import catalogue
    from planner.runtime.telemetry.schedule_activities import action_key

    folder = Path(directory)
    folder.mkdir(parents=True, exist_ok=True)
    completed = {action_key(action) for action in execution.executed_actions}
    with (folder / 'schedule.csv').open('w', encoding='utf-8', newline='') as stream:
        writer = csv.writer(stream)
        writer.writerow(['name', 'goal_id', 'kind', 'target_id', 'start_s', 'duration_s', 'executed'])
        for action in plan.actions:
            key = action_key(action)
            writer.writerow([*key, key in completed])
    if plan.status == 'FEASIBLE' and plan.actions:
        from planner.runtime.plots import render_plot
        (folder / 'schedule.png').write_bytes(render_plot(execution, 'schedule'))
    from planner.runtime.telemetry import telemetry_fields, telemetry_series
    samples = 0
    with (folder / 'telemetry.csv').open('w', encoding='utf-8', newline='') as stream:
        writer = csv.writer(stream)
        writer.writerow(['model', 'field', 'series', 'unit', 'time_s', 'value'])
        for twin in (execution, *models):
            if not twin.telemetry:
                continue
            samples += len(twin.telemetry)
            for channel in telemetry_fields(twin):
                field = channel['field']
                _, groups = telemetry_series(twin, field)
                for group in groups:
                    writer.writerows((twin.name, field, group['label'], channel['unit'], t, value)
                                     for t, value in group['points'])
    progress = catalogue(plan, world, execution.executed_actions)
    with (folder / 'goals.csv').open('w', encoding='utf-8', newline='') as stream:
        fields = ['id', 'source_id', 'status', 'required_s', 'scheduled_s', 'executed_s']
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction='ignore')
        writer.writeheader()
        writer.writerows(progress['requests'])
    network = plan.diagnostics.get('gds_search_view')
    if network:
        # Keep the original partial flag and goal → mode → resource links.
        (folder / 'gds.json').write_text(json.dumps(network, ensure_ascii=False), encoding='utf-8')
    partial = sum(row['status'] == 'partial' for row in progress['requests'])
    return dict(progress['summary'], partial_requests=partial, telemetry_samples=samples)


def summarize(rows, *, x, y, directory):
    """Export all observations and describe the response without dropping failed measurements."""
    from matplotlib.figure import Figure

    rows = list(rows)
    try:
        valid = all(isfinite(row.get(key)) for row in rows for key in (x, y))
    except (AttributeError, TypeError, ValueError, OverflowError):
        valid = False
    if not rows or not valid:
        raise PlannerError('STUDY_SERIES_INVALID', 'Для сравнения нужны конечные значения параметра и критерия')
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


def open_run(name, directory=None):
    """Read any intermediate result of a saved trial using the native project and artifact store."""
    from planner import MissionPlanner
    from planner.storage.local_project_store import ProjectStore

    store = ProjectStore(directory or os.getenv('PLANNER_DATA_ROOT', 'study'))
    return MissionPlanner(store.open(name), artifact_store=store)


def sweep(entry, change, score, *, x, y, values, maximize=False, directory=None):
    """Run a finite L1 search. Each observation refers to a separate native project."""
    from planner.client.project_inputs import create_project, load_experiment, run_local_experiment

    folder = Path(directory or os.getenv('PLANNER_DATA_ROOT', 'study'))
    calculate = load_experiment(entry)
    rows = []
    for value in values:
        if not isfinite(value):
            raise PlannerError('EXAMPLE_ARGUMENTS_INVALID', 'Укажите конечные значения ' + x)
        project = create_project(calculate)
        change(project, value)
        results = run_local_experiment(project, calculate, data_root=folder)
        plan, execution = results[:2]
        models = []
        if children := execution.provenance.get('model_results'):
            from planner.storage.local_project_store import ProjectStore
            from planner.storage.payloads import hydrate
            store = ProjectStore(folder)
            models = [hydrate(project.get_item(ref['name']), store, project.name) for ref in children.values()]
        details = analyze(plan, execution, folder / project.name, world=world_input(project).data, models=models)
        if plan.status != 'FEASIBLE' or not execution.success:
            raise PlannerError('EXAMPLE_EXECUTION_FAILED', 'Проверьте план и исполнение', parameter=x, value=value)
        metrics = score(results)
        if not isinstance(metrics, dict):
            metrics = {y: metrics}
        rows.append({x: value, **metrics, **details, 'project': project.name, 'execution': execution.name})
    stats = summarize(rows, x=x, y=y, directory=folder)
    best = (max if maximize else min)(rows, key=lambda row: row[y])
    print(json.dumps({'best': best, y: stats}, ensure_ascii=False))
    return best
