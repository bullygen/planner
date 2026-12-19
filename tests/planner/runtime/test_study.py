"""One edited world per trial, with the same calculation as the standalone program."""
import csv
import sys

import pytest


def test_sweep_uses_current_program_and_keeps_each_input_independent(tmp_path, monkeypatch):
    from planner.client.study import sweep

    (tmp_path / 'main.py').write_text("""
from planner.domain import MissionProject
from planner.presets.antenna import build_antenna_input

def make_project():
    project = MissionProject(name='start')
    project.add_item(build_antenna_input(scan_count=1))
    return project

def run_experiment(planner, project):
    intent = project.get_item('antenna-demo')
    return planner.schedule(intent), intent.seed
""")
    seen = []

    def change(project, seed):
        model = project.get_item('antenna-demo')
        seen.append(model.seed)
        model.seed = int(seed)

    def score(result):
        schedule, seed = result
        assert schedule.actions
        return {'objective': (seed-8)**2, 'scans': len(schedule.actions)}

    output = tmp_path / 'results'
    monkeypatch.setattr(sys, 'argv', ['variants.py', '--directory', str(output)])
    best = sweep(tmp_path / 'variants.py', change, score, x='seed', y='objective', values=[7, 8, 10])
    assert len(set(seen)) == 1
    assert best == {'seed': 8, 'objective': 0, 'scans': 1}
    with (output / 'results.csv').open() as stream:
        assert [float(row['objective']) for row in csv.DictReader(stream)] == [1, 0, 4]
    assert (output / 'results.png').read_bytes().startswith(b'\x89PNG')
    assert len(list((output / 'projects').glob('experiment-*'))) == 3


def test_statistics_keep_scale_and_fail_on_missing_measurements(tmp_path):
    from planner.client.study import summarize
    data = [{'x': 1, 'y': 6}, {'x': 2, 'y': 2}, {'x': 3, 'y': 1}]
    summary = summarize(data, x='x', y='y', directory=tmp_path)
    assert summary['mean'] == 3 and summary['median'] == 2 and summary['count'] == 3
    with pytest.raises(ValueError):
        summarize(data + [{'x': 4, 'y': float('nan')}], x='x', y='y', directory=tmp_path)


def test_component_uses_current_binding_after_input_rename():
    from types import SimpleNamespace
    from planner.client.study import world_input

    model = object()
    binding = {'component_id': 'body', 'input_ref': 'edited-model'}
    world = SimpleNamespace(format_id='experiment-system-1.0', data={'model_bindings': [binding]})
    project = SimpleNamespace(get_items=lambda: [model, world], get_item={'edited-model': model}.__getitem__)
    assert world_input(project, 'body') is model


def test_local_export_keeps_explicit_soap_tables_in_the_new_project(tmp_path):
    from runpy import run_path
    from planner.client.project_inputs import run_local_experiment
    from planner.plugins.twin.spacecraft.soap_storage import recorded_inputs

    source = tmp_path / 'Files'
    source.mkdir()
    (source / 'eop.txt').write_text('local table')
    project = run_path('tutorials/scenarios/S02/main.py')['make_project']()

    def inspect(planner, current):
        refs = recorded_inputs(planner.artifact_store, current.name)
        assert set(refs) == {'eop.txt'} and refs['eop.txt']['role'] == 'soap-input'

    run_local_experiment(project, inspect, ['--data-root', str(tmp_path / 'new'), '--soap-files', str(source)])
