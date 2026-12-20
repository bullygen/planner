"""One edited world per trial, with the same calculation as the standalone program."""
import csv
import json

import pytest


@pytest.mark.parametrize('scalar', [True, False])
def test_sweep_uses_current_program_and_keeps_each_input_independent(tmp_path, monkeypatch, scalar):
    from planner.runtime.telemetry import telemetry_fields, telemetry_series
    from planner.client.study import open_run, sweep

    (tmp_path / 'world.py').write_text("""
from planner import World
from planner.presets.antenna import build_antenna_input

def make_world():
    world = World.draft('antenna-world')
    world.settings(system_id='network', epoch_utc='2014-08-23T08:29:43.000Z', horizon_s=480.)
    world.component(ground_antenna='station', title='Trial')
    world.project.add_item(build_antenna_input(scan_count=1))
    return world
""")
    (tmp_path / 'main.py').write_text("""
def run_experiment(planner, project):
    intent = project.get_item('antenna-demo')
    plan = planner.check(planner.schedule(intent))
    return plan, planner.simulate(plan, seed=intent.seed), intent.seed
""")
    seen, recorded = [], {}

    def change(project, seed):
        model = project.get_item('antenna-demo')
        seen.append(model.seed)
        model.seed = int(seed)

    def score(result):
        schedule, execution, seed = result
        assert schedule.actions
        field = telemetry_fields(execution)[0]['field']
        recorded[seed] = execution.telemetry, field, telemetry_series(execution, field)
        if scalar:
            return (seed-8)**2
        return {'objective': (seed-8)**2, 'scans': len(schedule.actions)}

    output = tmp_path / 'results'
    monkeypatch.chdir(tmp_path.parent)
    best = sweep(tmp_path / 'variants.py', change, score, x='seed', y='objective', values=[7, 8, 10], directory=output)
    assert len(set(seen)) == 1
    assert best['seed'] == 8 and best['objective'] == 0
    if not scalar:
        assert best['scans'] == 1
    assert best['requests'] == best['completed_requests'] == 1
    with open_run(best['project'], output) as reader:
        execution = reader.materialize(reader.project.get_item(best['execution']))
        assert execution.success and execution.executed_actions and execution.telemetry
        raw, field, series = recorded[8]
        assert execution.telemetry == raw
        assert telemetry_series(execution, field) == series
        folder = output / best['project']
        assert (folder / 'schedule.png').read_bytes().startswith(b'\x89PNG')
        with (folder / 'telemetry.csv').open() as stream:
            points = [row for row in csv.DictReader(stream) if row['field'] == field]
        assert [(row['series'], float(row['time_s']), float(row['value'])) for row in points] == [
            (group['label'], t, value) for group in series[1] for t, value in group['points']]
        with (folder / 'schedule.csv').open() as stream:
            action, = csv.DictReader(stream)
        assert action['goal_id'] == execution.executed_actions[0].goal_id
        assert float(action['start_s']) == execution.executed_actions[0].start_s
        assert action['executed'] == 'True'
        view = json.loads((folder / 'gds.json').read_text())
        assert view['goals'][0]['modes'] and view['resources']
        assert view == execution.schedule.diagnostics['gds_search_view']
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
    from planner.client.project_inputs import create_project, load_experiment, run_local_experiment
    from planner.plugins.twin.spacecraft.soap_storage import recorded_inputs

    source = tmp_path / 'Files'
    source.mkdir()
    (source / 'eop.txt').write_text('local table')
    project = create_project(load_experiment('tutorials/scenarios/S02/main.py'))

    def inspect(planner, current):
        refs = recorded_inputs(planner.artifact_store, current.name)
        assert set(refs) == {'eop.txt'} and refs['eop.txt']['role'] == 'soap-input'

    run_local_experiment(project, inspect, data_root=tmp_path / 'new', soap_files=source)


def test_analysis_distinguishes_plan_goals_from_command_count(tmp_path):
    from types import SimpleNamespace
    from planner.client.study import analyze

    from planner.presets.antenna import build_antenna_input

    intent = build_antenna_input(scan_count=4)
    intent.snapshot.provenance['system_program'] = {'observation_goals': {
        'first': ['scan-0'], 'second': ['scan-1', 'scan-2'], 'absent': ['scan-3']}}
    def action(index, number, start, duration):
        return SimpleNamespace(name=str(number), goal_id=f'scan-{index}', start_s=start, duration_s=duration,
                               target_id='source-0', resources=[], kind='science_scan')

    first = intent.goals.items['scan-0'].duration_s
    actions = [action(0, 0, 0., first/2), action(0, 1, 50., first/2),
               action(1, 2, 100., first), action(2, 3, 150., first)]
    plan = SimpleNamespace(status='PARTIAL', snapshot=intent.snapshot, goals=intent.goals, actions=actions, diagnostics={})
    # The fourth receipt has the same ID but a different duration.
    execution = SimpleNamespace(executed_actions=actions[:3] + [action(2, 3, 150., first/3)], telemetry=[])
    observed = analyze(plan, execution, tmp_path)
    assert observed['requests'] == 3 and observed['completed_requests'] == observed['partial_requests'] == 1
    with (tmp_path / 'schedule.csv').open() as stream:
        assert [row['executed'] for row in csv.DictReader(stream)] == ['True','True','True','False']
    with (tmp_path / 'goals.csv').open() as stream:
        first_row, second, missed = csv.DictReader(stream)
    assert float(first_row['executed_s']) == first
    assert second['status'] == 'partial' and missed['status'] == 'unscheduled'
    assert not (tmp_path / 'gds.json').exists()


def test_study_examples_read_the_published_outputs():
    from runpy import run_path
    from types import SimpleNamespace
    plan = SimpleNamespace(actions=[])
    execution = SimpleNamespace(executed_actions=[SimpleNamespace(start_s=4., duration_s=3.)])
    estimate = SimpleNamespace(metrics={'sigma_ut1_s': 2.e-8})
    def score(code, *values):
        return run_path(f'tutorials/scenarios/{code}/variants.py')['score']((plan, execution, *values))
    assert score('S05', {'transfers': [{},{}]}) == dict(finish_s=7., transfers=2)
    assert score('S06', None, estimate)['sigma_ut1_s'] == 2.e-8
    assert score('S07', None, estimate, SimpleNamespace(name='trial'))['sigma_ut1_s'] == 2.e-8


def test_schedule_plot_separates_labels_without_losing_short_intervals():
    from matplotlib.figure import Figure
    from planner.domain import Action, ScheduleCandidate
    from planner.presets.antenna import build_antenna_input
    from planner.runtime.telemetry.schedule_plot import draw_schedule_rows

    intent = build_antenna_input(scan_count=3)
    plan = ScheduleCandidate(name='sky', snapshot=intent.snapshot, goals=intent.goals)
    for i, start in enumerate([0., 2., 200.]):
        plan.actions.append(Action(name=f'point-{i}', goal_id=f'scan-{i}', start_s=start, duration_s=2.,
                                   kind='science_scan', target_id='ICRF J094635.0+101706', resources=['receiver']))
    figure = Figure(figsize=(7, 4), layout='constrained')
    axis = figure.subplots()
    draw_schedule_rows(figure, axis, plan)
    figure.draw_without_rendering()
    assert len(axis.patches) == 3 and axis.texts
    boxes = [text.get_window_extent() for text in axis.texts if text.get_visible()]
    assert boxes and all(not left.overlaps(right) for i, left in enumerate(boxes) for right in boxes[i+1:])
