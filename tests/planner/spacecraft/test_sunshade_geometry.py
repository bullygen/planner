"""Проверка редактирования секций в открытом примере S08."""

from copy import deepcopy
import json
from pathlib import Path
import runpy

import pytest


TUTORIAL = Path(__file__).resolve().parents[3] / 'tutorials/scenarios/17_sunshade_geometry.py'


def test_right_section_can_rotate_independently():
    program = runpy.run_path(str(TUTORIAL))
    original = program['soap_configuration']()['geometry']['polygons']
    before = deepcopy(original)
    geometry = program['trial_geometry'](original, 3.5)
    left, right, *other = geometry['parameters']
    right['normal'][:] = [0., 0., 1.]
    other[0]['position'][0] += 1.
    assert left['normal'] == before['parameters'][0]['normal']
    assert right['position'][1] == 3.5
    assert original == before
    with pytest.raises(ValueError, match='выходит за раму'):
        program['trial_geometry'](original, 5.)


def test_compare_uses_both_executions_and_the_selected_geometry():
    compare = runpy.run_path(str(TUTORIAL))['compare']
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
