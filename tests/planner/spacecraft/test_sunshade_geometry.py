"""Проверка редактирования секций в открытом примере S08."""

from copy import deepcopy
import json
from pathlib import Path
import runpy
import shutil

import pytest
from planner.world_source import load_world_project
from planner.presets.radiometer import configure_screen


TUTORIAL = Path(__file__).resolve().parents[3] / 'tutorials/scenarios/S08/main.py'


def test_only_main_and_world_are_required(tmp_path, monkeypatch):
    from planner.program_source import program_bindings
    from planner.world_source import read_world_source

    for source in (TUTORIAL, TUTORIAL.with_name('world.py')):
        shutil.copyfile(source, tmp_path / source.name)
    monkeypatch.chdir(tmp_path.parent)
    program = runpy.run_path(str(tmp_path / 'main.py'))
    assert program_bindings(program['run_experiment']) == {'world': 'screen-trial'}
    original = load_world_project(tmp_path / 'main.py')
    model = original.get_item('telescope-trial').to_dict()
    world = original.get_item('screen-trial').to_dict()
    assert set(original.get_all()) == {'telescope-trial', 'screen-trial'}
    code = (tmp_path / 'world.py').read_text()
    assert read_world_source(code, world, {model['name']: model}) == {'world': world, 'models': {}}
    with pytest.raises(ValueError, match='выходит за раму'):
        configure_screen(load_world_project(TUTORIAL), right_y_m=5.)
    with pytest.raises(ValueError, match='конечной'):
        configure_screen(load_world_project(TUTORIAL), right_y_m=float('nan'))


def test_right_section_can_rotate_independently():
    program = runpy.run_path(str(TUTORIAL))
    original = load_world_project(TUTORIAL).get_item('telescope-trial')
    before = original.to_dict()
    trial = configure_screen(load_world_project(TUTORIAL), right_y_m=3.5).get_item('telescope-trial')
    left, right, *other = trial.scenario.config['soap_payload']['geometry']['polygons']['parameters']
    right['normal'][:] = [0., 0., 1.]
    other[0]['position'][0] += 1.
    assert left['normal'] == before['scenario']['config']['soap_payload']['geometry']['polygons']['parameters'][0]['normal']
    assert right['position'][1] == 3.5
    assert original.to_dict() == before


def test_s08_noise_trials_keep_the_geometry_fixed():
    program = runpy.run_path(str(TUTORIAL))
    assert 'L1_SEARCH' not in program
    program = runpy.run_path(str(TUTORIAL.with_name('variants.py')))
    settings = program['search_parameters']
    assert settings['variables'] == {'seed': 'measure/seed'}
    initial = settings['initial']
    entries = [dict(values=point, metrics=dict(chi_square=10., dof=10, peak=.05)) for point in initial]
    more = program['propose_next'](entries)
    assert more and not {p['seed'] for p in more}.intersection(p['seed'] for p in initial)
    entries[0]['metrics']['chi_square'] = 35.
    assert len(program['propose_next'](entries)) > len(more)


def test_compare_uses_both_executions_and_the_selected_geometry(monkeypatch):
    import sys
    # Reading saved outputs must not import the simulation stack in the script sandbox.
    monkeypatch.setitem(sys.modules, "planner.presets.radiometer", None)
    compare = runpy.run_path(str(TUTORIAL.with_name('variants.py')))['compare']
    inputs = {}
    peak = 'maximum_wheel_momentum_fraction'
    for prefix, y, load in [('', 3.5, .25), ('reference_', 2., .5)]:
        section = {'position': [-1.025, y, 0.], 'normal': [-1., 0., 0.]}
        scene = {'epoch_utc': '2014-08-23T08:29:43.000Z', 'horizon_s': 10.,
                 'provenance': {'system_program': {'binding_hash': str(y)}},
                 'config': {'soap_payload': {'geometry': {'polygons': {'parameters': [{}, section]}}}}}
        action = {'name': 'point', 'goal_id': 'scan', 'kind': 'point', 'target_id': 'star',
                  'start_s': 0., 'duration_s': 4., 'resources': ['scope'], 'parameters': {'band': 'GP3'}}
        plan = dict(scenario=scene, actions=[action], status='FEASIBLE', checked_hash=str(y))
        units = {f'{field}_{axis}': unit for field, unit in [('torque','N m'), ('center_of_pressure','m')]
                 for axis in 'xyz'}
        inputs[prefix + 'plan'] = plan
        inputs[prefix + 'execution'] = dict(schedule=plan, executed_actions=[action], success=True,
            metrics={peak: load}, metric_units={peak: '1'}, telemetry_units=units,
            telemetry=[dict(time_s=.5, torque_x=-.1, torque_y=0., torque_z=.2,
                            center_of_pressure_x=0., center_of_pressure_y=y, center_of_pressure_z=1.)])
        inputs[prefix + 'measurements'] = dict(schedule_hash=str(y), records=[{}], provenance={'measurement_hash': str(y)})
        inputs[prefix + 'estimate'] = dict(provenance={'schedule_hash': str(y), 'measurement_hash': str(y)},
            metrics={'observations': 1, 'identifiable': True, 'line_amplitude_sigma_jy': 2.},
            metric_units={'line_amplitude_sigma_jy': 'Jy'})
    inputs['search'] = dict(provenance={'system_design': {'binding_hash': '3.5'}},
        results={'objective_units': {'wheel_peak': '1'},
                 'front': [{'values': {'right_y_m': 4.}, 'objectives': {'wheel_peak': .2}}]})
    before = deepcopy(inputs)
    report = json.loads(json.dumps(compare(**inputs), allow_nan=False))
    saved = compare(**{key: value for key, value in inputs.items() if key != 'search'})
    assert saved == {key: value for key, value in report.items() if key != 'Поиск L1'}
    assert inputs == before
    assert report['Команд'] == 1 and report['Изменение пиковой доли'] == -.25
    assert report['Рабочий экран']['Положение секции, м'][1] == 3.5
    assert report['Опорный экран']['Центр давления, м'] == [0., 2., 1.]
    assert report['Рабочий экран']['Момент, Н·м'] == [-.1, 0., .2]
    assert report['Рабочий экран']['СКО амплитуды линии, Ян'] == 2.
    assert report['Поиск L1'][0]['Y, м'] == 4.
    with pytest.raises(ValueError, match='измерения'):
        compare(**(inputs | {'measurements': inputs['reference_measurements']}))
    foreign_search = inputs['search'] | {'provenance': {'system_design': {'binding_hash': '2.0'}}}
    with pytest.raises(ValueError, match='поиск L1'):
        compare(**(inputs | {'search': foreign_search}))
    inputs['reference_plan']['actions'][0]['start_s'] = 1.
    with pytest.raises(ValueError, match='команд'):
        compare(**inputs)
    before['execution']['success'] = False
    with pytest.raises(ValueError, match='SOAP'):
        compare(**before)


def test_s08_script_and_comparison_follow_renamed_world_and_model(tmp_path):
    text = TUTORIAL.with_name('world.py').read_text()
    (tmp_path / 'world.py').write_text(text.replace('screen-trial', 'new-screen').replace('telescope-trial', 'new-instrument'))
    # The IDE renames declarations and bindings, leaving the user's own helpers intact.
    main = tmp_path / 'main.py'
    main.write_text(TUTORIAL.read_text().replace('project.get_item("screen-trial")', 'project.get_item("new-screen")'))
    variant = runpy.run_path(str(TUTORIAL.with_name('variants.py')))
    trial = configure_screen(load_world_project(main), right_y_m=3.2, compact=True)
    reference = variant['reference_project'](trial)
    for project, y in ((trial, 3.2), (reference, 2.0)):
        model = project.get_item('new-instrument')
        section = model.scenario.config['soap_payload']['geometry']['polygons']['parameters'][1]
        assert section['position'][1] == y
        assert project.get_item('new-screen').data['horizon_s'] == 8.


def test_s08_short_uses_calibration_from_world(tmp_path):
    from astropy import units as u

    text = TUTORIAL.with_name('world.py').read_text()
    edited = text.replace("'sefd': 1000.0 * u.Jy", "'sefd': 1.8 * u.kJy")
    edited = edited.replace("'bandwidth': 1000000.0 * u.Hz", "'bandwidth': 2.0 * u.MHz")
    assert edited != text
    (tmp_path / 'world.py').write_text(edited)
    shutil.copyfile(TUTORIAL, tmp_path / 'main.py')
    module = runpy.run_path(str(tmp_path / 'main.py'))
    model = configure_screen(load_world_project(tmp_path / 'main.py'), compact=True).get_item('telescope-trial')
    registry = model.scenario.config['science']['radiometer']['parameter_registry']
    sefd = next(row for row in registry['parameters'] if row['parameter_id'] == 'sefd')
    assert (sefd['value'] * u.Unit(sefd['unit'])).to_value(u.Jy) == pytest.approx(1800.)
    band = next(row for row in registry['parameters'] if row['parameter_id'] == 'bandwidth')
    assert (band['value'] * u.Unit(band['unit'])).to_value(u.MHz) == pytest.approx(2.)


def test_study_runs_with_only_the_two_public_functions_of_a_board_program(tmp_path, monkeypatch):
    from types import SimpleNamespace
    main = runpy.run_path(str(TUTORIAL))
    script = runpy.run_path(str(TUTORIAL.with_name('variants.py')))
    observed = []

    def calculate(planner, project):
        observed.append(project.get_item('screen-trial').data['horizon_s'])
        return [SimpleNamespace(to_dict=lambda: {})] * 4

    args = SimpleNamespace(short=True, wheel_dumps=False, right_y_m=3., search_dir=None, study_dir=tmp_path)
    scope = script['study'].__globals__
    def launch(project, fn, **settings):
        assert fn is main['run_experiment']
        return calculate(None, project)
    monkeypatch.setitem(scope, 'run_local_experiment', launch)
    monkeypatch.setitem(scope, 'analyze', lambda p, e, path, **kwargs: path.mkdir(exist_ok=True))
    monkeypatch.setitem(scope, 'compare', lambda **results: results)
    result = script['study'](main['run_experiment'], args)
    assert observed == [8., 8.]
    assert result['plan'] == result['reference_estimate'] == {}
